import secrets
from datetime import datetime
from typing import Optional, Tuple

from django.apps import apps
from django.utils import timezone
from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import PasswordResetToken
from .services.emailer import send_password_reset_email


def get_auth_user_model():
    return apps.get_model("authentication", "User")


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._user = None

    def validate_email(self, value: str) -> str:
        normalized = value.strip().lower()
        self._user = (
            get_auth_user_model()
            .objects.only("user_id", "email")
            .filter(email=normalized)
            .first()
        )
        return normalized

    def _generate_token(self) -> Tuple[str, datetime]:
        # Keep trying until we hit a unique token (should be rare).
        for _ in range(3):
            candidate = secrets.token_urlsafe(32)
            if not PasswordResetToken.objects.filter(token=candidate).exists():
                expires_at = timezone.now() + timezone.timedelta(minutes=15)
                return candidate, expires_at
        raise RuntimeError("Unable to allocate unique password reset token")

    def _persist_token(self, token: str, expires_at) -> PasswordResetToken:
        PasswordResetToken.objects.filter(
            user=self._user, used=False, expires_at__lt=timezone.now()
        ).update(used=True)
        return PasswordResetToken.objects.create(
            user=self._user,
            token=token,
            expires_at=expires_at,
        )

    def save(self, **kwargs) -> Optional[PasswordResetToken]:
        if not self._user:
            # Avoid user enumeration: claim success without touching DB.
            return None

        token_value, expires_at = self._generate_token()
        token_obj = self._persist_token(token_value, expires_at)
        send_password_reset_email(self._user.email, token_value, expires_at)
        return token_obj


class PasswordResetConfirmSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=128)
    new_password = serializers.CharField(write_only=True, trim_whitespace=False)

    default_error_messages = {
        "invalid_token": "The password reset token is invalid, expired, or has already been used.",
    }

    def validate(self, attrs):
        now = timezone.now()
        token_value = attrs["token"]
        try:
            reset_token = (
                PasswordResetToken.objects.select_related("user")
                .filter(used=False, expires_at__gte=now)
                .get(token=token_value)
            )
        except PasswordResetToken.DoesNotExist as exc:
            raise serializers.ValidationError(
                {"token": self.error_messages["invalid_token"]}
            ) from exc

        user = reset_token.user
        try:
            validate_password(attrs["new_password"], user=user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"new_password": exc.messages}) from exc

        attrs["reset_token"] = reset_token
        attrs["user"] = user
        return attrs

    def save(self, **kwargs):
        reset_token: PasswordResetToken = self.validated_data["reset_token"]
        user = self.validated_data["user"]

        user.password = make_password(self.validated_data["new_password"])
        update_fields = ["password"]
        if hasattr(user, "last_accessed"):
            user.last_accessed = timezone.now()
            update_fields.append("last_accessed")
        user.save(update_fields=update_fields)

        PasswordResetToken.objects.filter(
            user=user, used=False, expires_at__lt=timezone.now()
        ).update(used=True)
        reset_token.used = True
        reset_token.save(update_fields=["used"])
        return user

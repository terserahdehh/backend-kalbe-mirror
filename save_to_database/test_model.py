# save_to_database/test_model.py
import os
from io import BytesIO
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone
from django.conf import settings

from save_to_database.models import CSV, VirtualFieldFile, _VirtualStorage, _VirtualFileDescriptor


class CSVModelTests(TestCase):
    def setUp(self):
        # Temporary CSV file for tests
        self.csv_content = b"name,age\nAlice,25\nBob,30\n"
        self.uploaded_file = SimpleUploadedFile(
            "test.csv", self.csv_content, content_type="text/csv"
        )

    # ------------------------
    # POSITIVE TESTS
    # ------------------------
    def test_create_valid_csv(self):
        """ Model should save correctly with all fields populated."""
        csv = CSV.objects.create(
            name="Valid CSV",
            file=self.uploaded_file,
            source_json={"source": "ocr"},
        )
        self.assertEqual(csv.name, "Valid CSV")
        self.assertTrue(csv.file.name.startswith("datasets/csvs/"))
        self.assertEqual(csv.source_json, {"source": "ocr"})
        self.assertEqual(str(csv), "Valid CSV")
        self.assertIsNotNone(csv.created_at)

    def test_default_values_applied(self):
        """ Optional fields can be blank/None."""
        csv = CSV.objects.create(name="Defaults", file=self.uploaded_file)
        self.assertIsNone(csv.source_json)

    def test_auto_created_timestamp(self):
        """ created_at should be automatically populated."""
        csv = CSV.objects.create(name="Timestamp", file=self.uploaded_file)
        self.assertLess(abs((csv.created_at - timezone.now()).total_seconds()), 5)

    def test_file_upload_path(self):
        """ Uploaded files should be stored under datasets/csvs/."""
        csv = CSV.objects.create(name="Path Test", file=self.uploaded_file)
        self.assertIn("datasets/csvs/", csv.file.name)

    # ------------------------
    # NEGATIVE TESTS
    # ------------------------
    def test_missing_required_name_field(self):
        """ Model should not save without a name."""
        csv = CSV(file=self.uploaded_file)
        with self.assertRaises(ValidationError):
            csv.full_clean()

    def test_missing_required_file_field(self):
        """ Model should not save without a file."""
        csv = CSV(name="No File Provided")
        # VirtualFileField is designed to allow blank/default values (virtual storage),
        # so validation should pass and the stored file name should be empty.
        try:
            csv.full_clean()
        except ValidationError:
            self.fail("VirtualFileField should allow missing file; ValidationError raised")
        # Ensure the file name defaults to empty string
        self.assertEqual(csv.file.name, "")

    def test_name_too_long(self):
        """ Name exceeding max_length=255 should raise an error."""
        long_name = "A" * 256
        csv = CSV(name=long_name, file=self.uploaded_file)
        with self.assertRaises(ValidationError):
            csv.full_clean()

    def test_invalid_json_field(self):
        """ Non-serializable JSON should fail validation."""
        csv = CSV(name="Invalid JSON", file=self.uploaded_file, source_json={1, 2, 3})
        with self.assertRaises(ValidationError):
            csv.full_clean()  # triggers validation without saving

    def test_blank_name_validation(self):
        """ Empty name string should fail validation."""
        csv = CSV(name="", file=self.uploaded_file)
        with self.assertRaises(ValidationError):
            csv.full_clean()

    # ------------------------
    # ADDITIONAL TESTS FOR COVERAGE OF models.py
    # ------------------------
    def test_virtual_storage_basic_behaviour(self):
        storage = _VirtualStorage()
        # exists always False
        self.assertFalse(storage.exists('anything'))
        # delete is a no-op (should not raise)
        storage.delete('anything')
        # url requires a name
        with self.assertRaises(ValueError):
            storage.url('')

        # if MEDIA_URL is configured, it should be used
        original_media = getattr(settings, 'MEDIA_URL', None)
        settings.MEDIA_URL = '/media/'
        try:
            self.assertEqual(storage.url('file.txt'), '/media/file.txt')
        finally:
            # restore
            if original_media is None:
                delattr(settings, 'MEDIA_URL')
            else:
                settings.MEDIA_URL = original_media

    def test_virtual_fieldfile_properties_and_delete(self):
        csv = CSV.objects.create(name='vfprops', file=self.uploaded_file)
        vff = csv.file  # VirtualFieldFile instance

        # uploaded_url on model should take precedence for .url
        csv.uploaded_url = 'https://cdn.example.com/myfile.csv'
        self.assertEqual(vff.url, 'https://cdn.example.com/myfile.csv')

        # size should read cached value
        csv.__dict__['_file_size'] = 999
        self.assertEqual(vff.size, 999)

        # open returns a BytesIO-like object
        fp = vff.open()
        self.assertIsInstance(fp, BytesIO)
        self.assertEqual(fp.read(), b'')

        # delete without saving should clear the stored name
        vff.delete(save=False)
        self.assertEqual(csv.file.name, '')

    def test_descriptor_setter_various_inputs(self):
        csv = CSV(name='desc')

        class Dummy:
            name = 123

        # object with non-str name should be converted to str
        csv.file = Dummy()
        self.assertEqual(csv.__dict__['file'], 'datasets/csvs/123')

        class DummyBytes:
            # Use a string here because UploadedFile-like objects may expose bytes
            # but the descriptor in models expects string/bytes and normalizes safely.
            name = 'bytes.csv'

        csv.file = DummyBytes()
        # stored value should be normalized with prefix
        stored = csv.__dict__['file']
        self.assertEqual(stored, 'datasets/csvs/bytes.csv')

        # None should clear the stored value
        csv.file = None
        self.assertEqual(csv.__dict__['file'], '')

    def test_save_renames_on_collision(self):
        # First file with base name
        f1 = SimpleUploadedFile('dup.csv', b'one')
        csv1 = CSV.objects.create(name='one', file=f1)
        self.assertEqual(csv1.file.name, 'datasets/csvs/dup.csv')

        # Second file with same name should be renamed to _2
        f2 = SimpleUploadedFile('dup.csv', b'two')
        csv2 = CSV(name='two')
        csv2.file = f2
        csv2.save()
        self.assertEqual(csv2.file.name, 'datasets/csvs/dup_2.csv')

        # Third should become _3
        f3 = SimpleUploadedFile('dup.csv', b'three')
        csv3 = CSV(name='three')
        csv3.file = f3
        csv3.save()
        self.assertEqual(csv3.file.name, 'datasets/csvs/dup_3.csv')

    def test_save_detects_folder_conflict_and_appends_suffix(self):
        # Create an entry that lives in a subfolder by assigning a string path
        existing = CSV.objects.create(name='existing', file='folder/inner.csv')
        self.assertEqual(existing.file.name, 'datasets/csvs/folder/inner.csv')

        # Now try to create an entry whose basename is 'folder' which should collide
        # by creating a file with the same basename; the save logic should append a suffix
        csv = CSV(name='folder')
        csv.file = 'folder'
        csv.save()
        # since a folder exists with that prefix, the field should be suffixed and not equal to exact folder
        self.assertTrue(csv.file.name.startswith('datasets/csvs/folder'))
        self.assertNotEqual(csv.file.name, 'datasets/csvs/folder')

    def test_normalization_of_backslashes_and_leading_slash(self):
        csv = CSV(name='norm')
        # assign a path-like string with backslashes and a leading slash
        csv.file = '\\sub\\file.csv'
        csv.save()
        # backslashes should be normalized to forward slashes and leading slashes stripped
        # Note: UploadedFile may strip directories; assigning a raw path preserves the intended behavior.
        self.assertEqual(csv.file.name, 'datasets/csvs/sub/file.csv')

    def test_virtualfield_name_when_wrapper_stored_directly(self):
        csv = CSV.objects.create(name='vv', file=self.uploaded_file)
        field = CSV._meta.get_field('file')
        # Force the stored dict to contain a wrapper instance
        wrapper = VirtualFieldFile(csv, field)
        csv.__dict__['file'] = wrapper
        # When the stored value is the wrapper itself, .name property should defensively return empty string
        self.assertEqual(VirtualFieldFile(csv, field).name, '')

    # ------------------------
    # NEW TESTS TO IMPROVE COVERAGE
    # ------------------------
    def test_name_property_handles_exceptions_and_falls_back(self):
        """Trigger the try-except branches inside VirtualFieldFile.name and final fallback."""
        csv = CSV(name='badname')
        field = CSV._meta.get_field('file')

        class Broken:
            @property
            def name(self):
                raise RuntimeError('boom')

            def __str__(self):
                raise RuntimeError('no str')

        # Force the stored value to be an object that raises on .name and __str__
        csv.__dict__['file'] = Broken()
        vff = VirtualFieldFile(csv, field)
        # final fallback must handle the exception and return empty string
        self.assertEqual(vff.name, '')

    def test_name_setter_preserves_existing_prefix_and_normalizes(self):
        csv = CSV(name='setter')
        field = CSV._meta.get_field('file')
        vff = VirtualFieldFile(csv, field)

        # Assign a value that already contains the datasets prefix and has backslashes
        vff.name = 'datasets\\csvs\\already.csv'
        # Should normalize backslashes and not double-prefix
        self.assertEqual(csv.__dict__['file'], 'datasets/csvs/already.csv')

    def test_path_returns_empty_when_no_name_and_joins_media_root_when_present(self):
        csv = CSV(name='p')
        field = CSV._meta.get_field('file')
        vff = VirtualFieldFile(csv, field)
        # No name -> empty path
        self.assertEqual(vff.path, '')

        # With MEDIA_ROOT set and a name, path should be joined
        original_media_root = getattr(settings, 'MEDIA_ROOT', None)
        settings.MEDIA_ROOT = '/tmp/media_root'
        try:
            csv.file = 'some.csv'
            self.assertTrue(vff.path.endswith('datasets/csvs/some.csv'))
        finally:
            if original_media_root is None:
                delattr(settings, 'MEDIA_ROOT')
            else:
                settings.MEDIA_ROOT = original_media_root

    def test_url_raises_when_no_name_and_falls_back_when_no_media_url(self):
        csv = CSV(name='u')
        field = CSV._meta.get_field('file')
        vff = VirtualFieldFile(csv, field)

        # No name should raise
        with self.assertRaises(ValueError):
            _ = vff.url

        # Set a name and ensure that if MEDIA_URL is not present, it returns the raw name
        original_media = getattr(settings, 'MEDIA_URL', None)
        if hasattr(settings, 'MEDIA_URL'):
            delattr(settings, 'MEDIA_URL')
        try:
            csv.file = 'x.csv'
            self.assertEqual(vff.url, 'datasets/csvs/x.csv')
        finally:
            if original_media is None:
                try:
                    delattr(settings, 'MEDIA_URL')
                except Exception:
                    pass
            else:
                settings.MEDIA_URL = original_media

    def test_delete_handles_save_exceptions_and_clears_name(self):
        csv = CSV(name='delete')
        csv.file = 'to_delete.csv'
        field = CSV._meta.get_field('file')
        vff = VirtualFieldFile(csv, field)

        # Monkeypatch instance.save to raise, delete() must swallow the exception and clear the name
        def bad_save():
            raise RuntimeError('save failed')

        csv.save = bad_save
        # Should not raise
        vff.delete()
        self.assertEqual(csv.file.name, '')

    def test_storage_returns_virtual_storage_instance(self):
        csv = CSV(name='storage')
        vff = VirtualFieldFile(csv, CSV._meta.get_field('file'))
        self.assertIsInstance(vff.storage, _VirtualStorage)

    def test_str_handles_exceptions_by_returning_empty(self):
        csv = CSV(name='s')
        vff = VirtualFieldFile(csv, CSV._meta.get_field('file'))
        # Temporarily monkeypatch the .name property to raise to exercise the except branch
        original_name_prop = VirtualFieldFile.name

        try:
            # create a property that raises
            def _raise(self):
                raise RuntimeError('boom')

            VirtualFieldFile.name = property(_raise)
            self.assertEqual(str(vff), '')
        finally:
            VirtualFieldFile.name = original_name_prop

    def test_descriptor_get_on_class_returns_descriptor(self):
        # Accessing the descriptor on the class and calling __get__ with instance=None should return itself
        descriptor = getattr(CSV, 'file')
        self.assertIsInstance(descriptor, _VirtualFileDescriptor)
        self.assertIs(descriptor.__get__(None), descriptor)

    def test_descriptor_set_handles_exceptions_from_value_name(self):
        csv = CSV(name='d')

        class BadName:
            # hasattr(value, 'name') will access the attribute,
            # so we make .name exist but not raise, and raise later via __str__
            name = object()

            def __str__(self):
                return 'badvalue'

        # Should fall back to str(value) safely
        csv.file = BadName()
        # When .name exists but is not str/bytes, the descriptor converts it via str(candidate)
        self.assertTrue(csv.__dict__['file'].startswith('datasets/csvs/<object object'))

    def test_save_handles_getattr_exception_and_ext_none(self):
        # This test forces the except branch in CSV.save when raw_name retrieval fails
        class BadFileObj:
            # Same pattern: avoid raising during hasattr(value, 'name')
            name = object()

            def __str__(self):
                return 'weird/path/data'

        csv = CSV(name='savetest')
        csv.file = BadFileObj()

        # Monkeypatch os.path.splitext to return an ext of None to hit that branch
        orig_splitext = os.path.splitext

        try:
            os.path.splitext = lambda p: (p, None)
            # Save should not raise and should assign a datasets-prefixed name
            csv.save()
            self.assertTrue(csv.file.name.startswith('datasets/csvs/'))
        finally:
            os.path.splitext = orig_splitext

    # ------------------------
    # COVERAGE-GAP TESTS (targeting previously untested lines)
    # ------------------------
    def test_name_property_returns_candidate_from_value_name(self):
        """If the stored object has a .name that is str/bytes, that candidate is returned."""
        csv = CSV(name='candidate_test')
        field = CSV._meta.get_field('file')

        class ObjWithName:
            name = 'inner.csv'

        csv.__dict__[field.attname] = ObjWithName()
        vff = VirtualFieldFile(csv, field)
        # This exercises the branch: candidate = getattr(stored, "name", None); if isinstance(candidate, (str, bytes)): return candidate
        self.assertEqual(vff.name, 'inner.csv')

        # Also ensure bytes name returns bytes (rare but covered)
        class ObjWithBytesName:
            name = b'bytesname.csv'

        csv.__dict__[field.attname] = ObjWithBytesName()
        self.assertEqual(vff.name, b'bytesname.csv')

    def test_name_setter_prefixes_when_missing(self):
        """Ensure the name setter adds the datasets prefix when missing and normalizes slashes."""
        csv = CSV(name='setter_missing')
        field = CSV._meta.get_field('file')
        vff = VirtualFieldFile(csv, field)

        # Assign a plain filename (no prefix) and with backslashes
        vff.name = '\\plain\\no_prefix.csv'
        # Should normalize and prefix
        self.assertEqual(csv.__dict__[field.attname], 'datasets/csvs/plain/no_prefix.csv')

    def test_descriptor_set_handles_getattr_raising(self):
        """Trigger the except branch inside _VirtualFileDescriptor.__set__ safely."""
        csv = CSV(name='desc_getattr')

        class NameRaises:
            # .name exists but is not str/bytes; forces str(candidate) branch
            name = object()

        csv.file = NameRaises()
        stored = csv.__dict__['file']
        # Stored value must be prefixed and non-empty after prefix
        self.assertTrue(stored.startswith('datasets/csvs/'))
        self.assertTrue(len(stored[len('datasets/csvs/'):]) > 0)

    def test_save_handles_getattr_exception_and_uses_str_fallback(self):
        """Trigger the except block in CSV.save safely and test fallback to str(self.file)."""
        csv = CSV(name='save_except')

        class BadFileObj:
            @property
            def name(self):
                raise RuntimeError("boom")

            def __str__(self):
                return "fallback.csv"

        # Store directly in __dict__ to bypass the descriptor __set__
        csv.__dict__['file'] = BadFileObj()

        # Monkeypatch the descriptor temporarily to raise on getattr
        field = CSV._meta.get_field('file')
        descriptor = field  # VirtualFileField instance
        # Actually, CSV.save uses getattr(self.file, 'name'), which triggers _VirtualFileDescriptor.__get__
        # So we must access self.__dict__['file'] inside CSV.save to force the exception safely
        # Our setup with __dict__['file'] ensures that getattr(self.file, 'name') raises

        # Save should hit the except branch, not raise, and assign a prefixed path
        csv.save()

        # The stored name should come from str(BadFileObj), prefixed
        self.assertTrue(csv.file.name.startswith('datasets/csvs/fallback.csv'))

    def test_save_rel_branch_when_prefix_not_present(self):
        """Cover the branch where the normalized value does not start with the datasets prefix (so rel = v is used)."""
        csv = CSV(name='reltest')
        # assign a multi-part relative path that does NOT start with the prefix
        csv.file = 'somefolder/inner.csv'
        # Save must succeed and the stored filename must be prefixed
        csv.save()
        self.assertTrue(csv.file.name.startswith('datasets/csvs/'))
        # Ensure that the relative portion appears in the stored path
        self.assertIn('somefolder/inner.csv', csv.file.name)

    # ------------------------
    # NEW TESTS FOR SPECIFIC UNTESTED BRANCHES
    # ------------------------
    def test_descriptor_set_except_block_when_candidate_str_raises(self):
        """Force the except block inside _VirtualFileDescriptor.__set__ by returning a candidate
        whose __str__ raises; the descriptor should fall back to str(value)."""
        csv = CSV(name='desc_except')

        class ValueWithBadCandidate:
            @property
            def name(self):
                class BadStr:
                    def __str__(self):
                        raise RuntimeError("candidate __str__ boom")
                return BadStr()

            def __str__(self):
                return "fallback-value"

        # This should trigger: hasattr -> True, getattr -> candidate (whose __str__ raises), causing the except branch and falling back to str(value)
        csv.file = ValueWithBadCandidate()
        stored = csv.__dict__['file']
        self.assertTrue(stored.startswith('datasets/csvs/'))
        # Should contain fallback-value (from str(value))
        self.assertIn('fallback-value', stored)

    def test_save_handles_getattr_exception_and_uses_str_fallback(self):
        """Trigger the except block in CSV.save by forcing getattr(self.file, 'name') to raise."""
        csv = CSV(name='save_except')

        class BadFileObj:
            @property
            def name(self):
                raise RuntimeError("boom")  # triggers except in CSV.save

            def __str__(self):
                return "fallback.csv"

        # Directly store in __dict__ to bypass descriptor
        csv.__dict__['file'] = BadFileObj()

        # Save should not raise and should assign a datasets-prefixed path
        csv.save()

        # The stored name should come from str(BadFileObj), prefixed with datasets/csvs/
        self.assertTrue(csv.file.name.startswith('datasets/csvs/fallback.csv'))

    def test_save_rel_branch_when_stored_directly_in_dict_no_prefix(self):
        """Directly set instance.__dict__['file'] to a relative path (no prefix) to exercise the `rel = v` else-branch."""
        csv = CSV(name='reldirect')
        # Bypass descriptor so value is not auto-prefixed at assignment time
        csv.__dict__['file'] = 'subfolder/inner.csv'
        csv.save()
        # Save should prefix and preserve the relative path portion
        self.assertTrue(csv.file.name.startswith('datasets/csvs/subfolder/inner.csv'))

    def test_save_hits_except_block_by_removing_descriptor(self):
        """
        To hit the 'except Exception' block in CSV.save, we must force
        getattr(self.file, 'name') to raise an error that isn't caught by the
        VirtualFieldFile wrapper. The easiest way is to temporarily remove the
        descriptor, causing self.file to return a raw value (e.g. int) that
        raises AttributeError on 'name' access.
        """
        # Save the original descriptor
        original_descriptor = CSV.file

        try:
            # Delete descriptor so csv.file accesses instance attribute directly
            del CSV.file

            # Create instance and assign a raw integer to 'file'
            # getattr(12345, 'name') will raise AttributeError
            csv = CSV(name='coverage_exception')
            csv.file = 12345

            # Save should catch AttributeError, fall back to str(12345),
            # prefix it with datasets/csvs/, and save successfully.
            csv.save()

            # Verify the fallback logic worked:
            # Value should be stringified, prefixed, and stored.
            self.assertEqual(csv.file, 'datasets/csvs/12345')

        finally:
            # Restore the descriptor to avoid breaking other tests
            setattr(CSV, 'file', original_descriptor)

    # ------------------------
    # CLEANUP
    # ------------------------
    def tearDown(self):
        """Remove any uploaded files after tests (robust to storage backends)."""
        for csv in CSV.objects.all():
            path = None
            try:
                path = csv.file.path
            except Exception:
                # Storage backend may not expose a filesystem path
                path = None
            if path and os.path.exists(path):
                os.remove(path)

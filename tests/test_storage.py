from datetime import datetime, timezone

import pytest

from iteka.storage import download_dir

NEW = datetime(2030, 1, 1, tzinfo=timezone.utc)


class FakeS3:
    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects, self.downloads = objects, 0

    def get_paginator(self, name):
        return self

    def paginate(self, Bucket, Prefix):
        yield {"Contents": [{"Key": k, "Size": len(v), "LastModified": NEW}
                            for k, v in self.objects.items() if k.startswith(Prefix)]}

    def download_file(self, bucket, key, path):
        self.downloads += 1
        with open(path, "wb") as fh:
            fh.write(self.objects[key])


def test_download_mirrors_the_layout_and_skips_what_is_here(tmp_path):
    s3 = FakeS3({"iteka/silver/cards/dt=1/c.parquet": b"abc", "iteka/raw/x": b"no"})
    assert download_dir("silver", tmp_path, s3, "b") == (1, 0)
    assert (tmp_path / "silver" / "cards" / "dt=1" / "c.parquet").read_bytes() == b"abc"
    s3.objects["iteka/silver/cards/dt=1/c.parquet"] = b"abcd"  # rebuilt on the VM
    assert download_dir("silver", tmp_path, s3, "b") == (1, 0)
    assert not (tmp_path / "raw").exists()


def test_a_key_cannot_write_outside_the_data_folder(tmp_path):
    with pytest.raises(ValueError):
        download_dir("silver", tmp_path / "data", FakeS3({"iteka/silver/../../evil": b"x"}), "b")

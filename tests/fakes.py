import io


class FakeClient:
    def __init__(self, keys=()):
        self.objects = {k: {} for k in keys}
        self.deleted = []

    def put_object(self, **kw):
        self.objects[kw["Key"]] = kw

    def upload_file(self, Filename, Bucket, Key, ExtraArgs=None):
        with open(Filename, "rb") as f:
            self.objects[Key] = {"Key": Key, "Body": f.read(), **{k: v for k, v in (ExtraArgs or {}).items()}}

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key]["Body"])}

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        client = self

        class P:
            def paginate(self, Bucket, Prefix):
                keys = [k for k in client.objects if k.startswith(Prefix)]
                yield {"Contents": [{"Key": k} for k in keys]} if keys else {}

        return P()

    def delete_objects(self, Bucket, Delete):
        for o in Delete["Objects"]:
            self.deleted.append(o["Key"])
            self.objects.pop(o["Key"], None)

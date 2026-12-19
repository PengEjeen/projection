"""npz artifacts carry schema: 1; readers reject anything else."""
import numpy as np

SCHEMA = 1


def save_npz(path, **arrays):
    if "schema" in arrays:
        raise ValueError("'schema' is reserved")
    np.savez_compressed(path, schema=np.int32(SCHEMA), **arrays)


def load_npz(path):
    path = str(path)
    if not path.endswith(".npz"):
        path += ".npz"  # np.savez_compressed appends it on save
    with np.load(path) as z:
        d = {k: z[k] for k in z.files}
    if "schema" not in d or int(d["schema"]) != SCHEMA:
        raise ValueError(f"{path}: unsupported schema {d.get('schema')!r} (want {SCHEMA})")
    del d["schema"]
    return d

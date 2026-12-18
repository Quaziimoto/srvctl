import json

from srvctl.history import append_sample, load_samples, predict_full_days, smart_growing

DAY = 86400.0
GB = 1 << 30


def series(per_day_gb, days, total_gb=200, start_used_gb=50):
    return [
        {"t": d * DAY, "fs": {"/srv": (start_used_gb + per_day_gb * d) * GB}, "fs_total": {"/srv": total_gb * GB}}
        for d in range(days)
    ]


def test_predict_linear():
    # used 50..140 GB over 10 days (10 GB/day), latest free = 60 GB -> 6 days
    samples = series(10, 10)
    assert abs(predict_full_days(samples, "/srv") - 6.0) < 0.1


def test_predict_none_when_flat():
    assert predict_full_days(series(0, 10), "/srv") is None


def test_predict_none_when_shrinking():
    assert predict_full_days(series(-5, 10), "/srv") is None


def test_predict_none_insufficient():
    assert predict_full_days(series(10, 1), "/srv") is None
    short = [{"t": 0, "fs": {"/srv": 1}, "fs_total": {"/srv": 10}}, {"t": 3600, "fs": {"/srv": 2}, "fs_total": {"/srv": 10}}]
    assert predict_full_days(short, "/srv") is None


def test_predict_uses_last_14_days_only():
    old = series(0, 20)  # flat for days 0-19, outside the 14-day window
    recent = [{"t": (30 + d) * DAY, "fs": {"/srv": (50 + 5 * d) * GB}, "fs_total": {"/srv": 200 * GB}} for d in range(14)]
    days = predict_full_days(old + recent, "/srv")
    # last used 115 GB, free 85 GB, 5 GB/day -> 17 days
    assert abs(days - 17.0) < 0.2


def test_append_and_load(tmp_path):
    path = tmp_path / "sub" / "history.jsonl"
    append_sample(str(path), {"fs": {"/": 1}}, now=100.0)
    append_sample(str(path), {"fs": {"/": 2}}, now=200.0)
    samples = load_samples(str(path))
    assert [s["t"] for s in samples] == [100.0, 200.0]
    assert samples[1]["fs"] == {"/": 2}


def test_rotation_drops_old(tmp_path):
    path = tmp_path / "h.jsonl"
    with open(path, "w") as fh:
        for i in range(12000):
            fh.write(json.dumps({"t": float(i), "pad": "x" * 80}) + "\n")
    now = 100 * DAY
    append_sample(str(path), {"fs": {}}, now=now, keep_days=90)
    samples = load_samples(str(path))
    assert samples[-1]["t"] == now
    assert all(s["t"] >= now - 90 * DAY for s in samples)


def test_corrupt_line_skipped(tmp_path):
    path = tmp_path / "h.jsonl"
    path.write_text('{"t": 1}\nnot json\n{"t": 2}\n')
    assert [s["t"] for s in load_samples(str(path))] == [1, 2]


def test_missing_file_is_empty(tmp_path):
    assert load_samples(str(tmp_path / "nope")) == []


def test_unwritable_path_is_silent():
    append_sample("/proc/srvctl-cannot-write/history.jsonl", {"fs": {}}, now=1.0)


def test_smart_growing():
    samples = [
        {"t": 0, "smart": {"sdc": {"reallocated": 8}}},
        {"t": DAY, "smart": {"sdc": {"reallocated": 8}}},
        {"t": 2 * DAY, "smart": {"sdc": {"reallocated": 12}}},
    ]
    assert smart_growing(samples, "sdc", "reallocated") is True
    assert smart_growing(samples[:2], "sdc", "reallocated") is False
    assert smart_growing(samples, "sdb", "reallocated") is False

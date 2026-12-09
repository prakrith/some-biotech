import requests

from ngs_transfer_basespace.basespace import BaseSpace
from ngs_transfer_basespace.errors import PermanentError
from ngs_transfer_basespace.transfer import redact

URL = "https://bucket.s3.us-east-1.amazonaws.com/a/b.cbcl?X-Amz-Credential=AKIA%2Fx&X-Amz-Signature=abc"


def test_redact_strips_presigned_query():
    err = requests.ConnectionError(f"Max retries exceeded with url: {URL} (Caused by ...)")
    out = redact(err)
    assert "X-Amz" not in out and "AKIA" not in out
    assert "b.cbcl?<redacted>" in out


class _Resp:
    status_code = 302
    headers = {"Location": "https://elsewhere.example/steal"}


def test_api_calls_do_not_follow_redirects(monkeypatch):
    bs = BaseSpace("https://api.basespace.illumina.com", "token")
    seen = {}

    def fake_get(url, **kw):
        seen.update(kw)
        return _Resp()

    monkeypatch.setattr(bs.http, "get", fake_get)
    try:
        bs.run("1")
    except PermanentError as e:
        assert "redirect" in str(e)
    else:
        raise AssertionError("redirect should be an error")
    assert seen["allow_redirects"] is False

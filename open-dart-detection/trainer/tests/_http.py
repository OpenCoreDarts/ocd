"""What httpx raises when central refuses a request, with a real response in it."""
import httpx


def refused(status, body=None):
    """The HTTPStatusError of an answer `status` with the JSON `body`."""
    req = httpx.Request("POST", "http://central.test/v1")
    return httpx.HTTPStatusError(str(status), request=req,
                                 response=httpx.Response(status, json=body or {}, request=req))

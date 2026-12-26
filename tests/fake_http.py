"""A minimal HTTP response for download tests."""
import io


class FakeResponse(io.BytesIO):
    def __init__(self, body, declared=None):
        super().__init__(body)
        self.headers = {'Content-Length': str(len(body) if declared is None else declared)}

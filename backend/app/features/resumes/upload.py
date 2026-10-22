"""Bound multipart requests before parsing; keep uploaded bytes in memory."""
from fastapi import HTTPException, Request
from fastapi.routing import APIRoute
from starlette.formparsers import MultiPartException, MultiPartParser

from .documents import MAX_BYTES

MAX_REQUEST_BYTES = MAX_BYTES + 128 * 1024


class MemoryMultipartParser(MultiPartParser):
    # The stream limit is enforced before bytes enter this buffer, so it never
    # rolls over to a temporary disk file. No process-wide parser settings change.
    spool_max_size = MAX_REQUEST_BYTES + 1
    max_file_size = MAX_REQUEST_BYTES + 1  # Older compatible Starlette releases.


class MemoryUploadRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def upload_handler(request: Request):
            if request.method != "POST" or not request.headers.get("content-type", "").startswith("multipart/form-data"):
                return await handler(request)
            length = request.headers.get("content-length")
            if length is not None:
                try:
                    size = int(length)
                except ValueError:
                    raise HTTPException(400, "Invalid Content-Length.") from None
                if size < 0:
                    raise HTTPException(400, "Invalid Content-Length.")
                if size > MAX_REQUEST_BYTES:
                    raise HTTPException(413, "Upload exceeds the supported request size.")

            async def bounded_stream():
                total = 0
                async for chunk in request.stream():
                    total += len(chunk)
                    if total > MAX_REQUEST_BYTES:
                        raise HTTPException(413, "Upload exceeds the supported request size.")
                    yield chunk

            parser = MemoryMultipartParser(request.headers, bounded_stream(), max_files=1, max_fields=2)
            form = None
            try:
                form = await parser.parse()
                request._form = form
                return await handler(request)
            except MultiPartException as exc:
                raise HTTPException(400, exc.message) from None
            finally:
                if form is not None:
                    await form.close()
                # Also close partial uploads on a malformed/truncated stream.
                for file in parser._files_to_close_on_error:
                    file.close()

        return upload_handler

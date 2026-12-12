"""Answer types a route returns; apart from the transport, which reads process
configuration."""
import pathlib
import typing


class FileAnswer(typing.NamedTuple):
    path: pathlib.Path
    mime: str


class BytesAnswer(typing.NamedTuple):
    data: bytes
    mime: str
    headers: tuple

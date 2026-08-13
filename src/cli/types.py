from argparse import ArgumentParser, Namespace
from typing import ClassVar, Literal, Protocol

type CommandName = Literal[
    "posts",
    "playlists",
    "subscribers",
    "audios",
    "compress",
    "uncompress",
    "status",
]


class Command(Protocol):
    """What `cli.build_parser` needs of a subcommand.

    Every command class is annotated against this and the registry is typed
    `tuple[type[Command], ...]`, so a command that forgets `add_args` — or names itself
    something not in `CommandName` — is a type error rather than an AttributeError at
    startup.
    """

    name: ClassVar[CommandName]
    help: ClassVar[str]

    @staticmethod
    def add_args(parser: ArgumentParser) -> None: ...

    @staticmethod
    def run(args: Namespace) -> None: ...

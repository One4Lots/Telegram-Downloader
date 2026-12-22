"""Errors whose text is meant to be read by the person running the tool."""


class TgdlError(Exception):
    """Something went wrong that the user can understand and usually fix."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


class Halt(TgdlError):
    """Trouble that every remaining file would run into as well, so all work stops."""


class NetworkDown(Halt):
    pass


class DiskFull(Halt):
    pass


class LoginEnded(Halt):
    def __init__(self) -> None:
        super().__init__(
            "Telegram has ended this login.",
            "Run `tgdl login` to connect your account again.",
        )


class TooFast(Halt):
    """Telegram wants a pause that is longer than anyone would sit through."""

    def __init__(self, seconds: int):
        super().__init__(
            f"Telegram wants this account to take a break for {seconds / 3600:.0f} hours.",
            "Nothing is lost. Run the same command after that and it continues.",
        )

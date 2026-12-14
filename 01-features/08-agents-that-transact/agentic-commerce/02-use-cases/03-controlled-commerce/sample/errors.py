"""The one exception type the sample's commands use to stop with an exit code and a message."""


class Fatal(SystemExit):
    """Stop the command. `code` is the exit status (2 = fix your config, 1 = runtime failure).

    The message never contains secret values, URLs from Payments or full ARNs.
    """

    def __init__(self, code: int, message: str):
        super().__init__(code)
        self.message = message

    def __str__(self) -> str:
        return self.message

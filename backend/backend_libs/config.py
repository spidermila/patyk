class Config:
    def __init__(
            self,
            private_key_file: str = '',
    ) -> None:
        self.username = ''
        self.port: int | None = None
        self.log_dir: str = ''
        self.private_key_file = private_key_file

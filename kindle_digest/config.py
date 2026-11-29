from dataclasses import dataclass, fields
import os
from pathlib import Path
import tomllib
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Config:
    base_url: str = "http://localhost:5000"
    newsletters: tuple = ("ai", "data")
    max_picks: int = 5
    max_age_days: int = 7
    timezone: str = "America/Los_Angeles"
    schedule_time: str = "08:30"
    output_dir: str = "digest-output"
    codex_bin: str = "codex"
    model: str = ""
    codex_timeout: int = 240
    delivery_enabled: bool = False
    kindle_address: str = ""
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_username: str = ""
    sender_address: str = ""
    smtp_password_file: str = ""

    @classmethod
    def load(cls, path):
        path = Path(path).resolve()
        with path.open("rb") as handle:
            values = tomllib.load(handle)
        unknown = set(values) - {field.name for field in fields(cls)}
        if unknown:
            raise ValueError(f"Unknown configuration keys: {', '.join(sorted(unknown))}")
        # Unraid exposes these as editable template fields. Environment values
        # override the base TOML, while the SMTP password stays in a private file.
        for field in fields(cls):
            name = {'kindle_address': 'KINDLE_ADDRESS', 'timezone': 'TZ'}.get(
                field.name, 'KINDLE_' + field.name.upper())
            if name not in os.environ:
                continue
            value = os.environ[name]
            if isinstance(field.default, bool):
                if value.lower() not in ('true', 'false'):
                    raise ValueError(f'{name} must be true or false')
                value = value.lower() == 'true'
            elif isinstance(field.default, int):
                value = int(value)
            elif isinstance(field.default, tuple):
                value = tuple(item.strip() for item in value.split(',') if item.strip())
            values[field.name] = value
        for key in ("output_dir", "smtp_password_file"):
            if values.get(key):
                values[key] = str((path.parent / Path(values[key]).expanduser()).resolve())
        values.setdefault("output_dir", str(path.parent / "digest-output"))
        if "newsletters" in values:
            values["newsletters"] = tuple(values["newsletters"])
        config = cls(**values)
        ZoneInfo(config.timezone)
        hour, minute = map(int, config.schedule_time.split(":"))
        if not (0 <= hour < 24 and 0 <= minute < 60):
            raise ValueError("schedule_time must be HH:MM")
        if not config.newsletters or any(x not in ("ai", "data", "tech", "devops", "product") for x in config.newsletters):
            raise ValueError("newsletters must contain supported TLDR newsletter names")
        if not 1 <= config.max_picks <= 5 or config.max_age_days < 0:
            raise ValueError("max_picks must be 1–5; max_age_days must be nonnegative")
        if config.codex_timeout <= 0 or not 1 <= config.smtp_port <= 65535:
            raise ValueError("Invalid Codex timeout or SMTP port")
        if type(config.delivery_enabled) is not bool:
            raise ValueError("delivery_enabled must be a boolean")
        return config

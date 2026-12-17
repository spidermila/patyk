import pathlib
from typing import Any

import yaml
from backend_libs.config import Config
from backend_libs.device import Device
from backend_libs.logger import Logger


class ConfigManager:
    def __init__(self, filename: str | pathlib.Path) -> None:
        self.filename = filename
        self.config_dict: Any

    def load_dict(
        self,
        config_dict: dict[str, Any],
    ) -> tuple[list[Device], Logger]:
        self.config_dict = config_dict
        devices: list[Device] = []
        gl = self.config_dict['global']
        cfg = Config(
            private_key_file=gl.get('private_key_file', ''),
        )
        cfg.username = gl.get('username')
        cfg.port = gl.get('port')
        cfg.log_dir = gl.get('log_dir')
        logger = Logger(cfg.log_dir)

        devs = self.config_dict['devices']
        for dev in devs:
            # Use username from device, global or skip device
            if 'username' in dev:
                username = dev['username']
            elif cfg.username:
                username = cfg.username
            else:
                logger.log(
                    'warning',
                    'config',
                    f"Username not specified for device {dev['name']} "
                    'nor globally, skipping',
                    stdout=True,
                )
                continue
            # Use port from device, global or 22
            if 'port' in dev:
                port = dev['port']
            elif cfg.port:
                port = cfg.port
            else:
                port = 22

            if 'capsman' in dev:
                capsman = dev['capsman']
            else:
                logger.log(
                    'warning',
                    'config',
                    f"Capsman not specified for device {dev['name']}, "
                    'skipping',
                    stdout=True,
                )
                continue

            if 'wifi' in dev:
                wifi = dev['wifi']
            else:
                logger.log(
                    'warning',
                    'config',
                    f"Wifi not specified for device {dev['name']}, "
                    'skipping',
                    stdout=True,
                )
                continue

            if capsman and wifi:
                logger.log(
                    'warning',
                    'config',
                    f"Device {dev['name']} has both capsman and wifi set, "
                    'using capsman',
                    stdout=True,
                )

            # Create new device
            new_device = Device(
                conf=cfg,
                name=dev['name'],
                address=dev['address'],
                capsman=capsman,
                port=port,
                username=username,
                logger=logger,
            )
            devices.append(new_device)
        return (devices, logger)

    def _load(self) -> Any:
        """The parsed file, or None if it is unreadable, not UTF-8 or not
        valid YAML."""
        try:
            with open(self.filename) as stream:
                return yaml.safe_load(stream)
        except (OSError, ValueError, yaml.YAMLError) as e:
            print(f'Config file {self.filename} not loaded: {e!r}')
            return None

    def read_config(self) -> Any:
        return self._load()

    def read_password(self) -> str | None:
        """global.password, or None if the file is absent or unusable."""
        data = self._load()
        gl = data.get('global') if isinstance(data, dict) else None
        return gl.get('password') if isinstance(gl, dict) else None

    def check_config_file(self) -> bool:
        mandatory_device_options = ['name', 'address', 'capsman', 'wifi']
        data = self._load()
        if not isinstance(data, dict):
            print('Config file is not a mapping!')
            return False
        ok = True
        if 'global' not in data:
            print('Config file missing the "global" section')
            ok = False
        if 'devices' not in data:
            print('Config file missing the "devices" section')
            ok = False
        if ok:
            if not isinstance(data['global'], dict):
                print('global section is not a dict!')
                ok = False
            if not isinstance(data['devices'], list):
                print('devices section is not a list!')
                ok = False
        if ok:
            # check missing mandatory device options
            missing_options = []
            if len(data['devices']) > 0:
                for device in data['devices']:
                    if not isinstance(device, dict):
                        print('Device entry is not dict!')
                        print('entry:')
                        print(device)
                        ok = False
                    else:
                        for option in mandatory_device_options:
                            if option not in device:
                                missing_options.append(option)
                                ok = False
                        if len(missing_options) > 0:
                            print('Missing mandatory device options:')
                            for mo in missing_options:
                                print(mo)
            else:
                print('No devices specified!')
                ok = False
        return ok

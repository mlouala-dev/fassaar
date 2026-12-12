import os
from pathlib import Path

import yaml


class ConfigObject:
    def __init__(self, path: str, *, defaults: str):
        self.path = Path(path)
        source = self.path if self.path.is_file() else Path(defaults)
        with source.open(encoding='utf-8') as config_file:
            self.sections = yaml.safe_load(config_file)

    def __getattribute__(self, name: str):
        if name in ('sections', 'save', 'display', 'modify', 'path', 'getAppDataPath', 'getLocalPath', 'getRule'):
            return super().__getattribute__(name)
        else:
            return self.sections[name]

    @staticmethod
    def getAppDataPath(*elts):
        local_data = os.environ.get('LOCALAPPDATA') or os.environ.get('XDG_DATA_HOME')
        if not local_data:
            local = Path('AppData', 'Local') if os.name == 'nt' else Path('.local', 'share')
            local_data = Path.home() / local
        folder = Path(local_data, 'Fassaar')
        folder.mkdir(parents=True, exist_ok=True)
        return str(folder.joinpath(*elts))

    @staticmethod
    def getLocalPath(*elts):
        return os.path.join(os.path.dirname(__file__), *elts)

    @staticmethod
    def getRule(rule: str, globs: dict, locs: dict):
        return eval(open(ConfigObject.getAppDataPath('rules', f'{rule}.rule'), 'r').read(), globs, locs)

    def display(self):
        result = ['Configuration File']
        for section in self.sections:
            result.append(f'[{section}]')
            for option in self.sections[section]:
                result.append(f'  {option} : {self.sections[section][option]}')
        return '\n'.join(result)

    def save(self):
        with open(self.path, 'w', encoding='utf-8') as f:
            yaml.dump(self.sections, f, default_flow_style=False, encoding='utf-8')

    def modify(self, section, parameter, value):
        params = None

        if ':' in section:
            params = section.split(':')

        try:
            if params:
                if len(params) == 2:
                    self.sections[params[0]][params[1]][parameter] = value
                elif len(params) == 3:
                    self.sections[params[0]][params[1]][params[2]][parameter] = value
            else:
                self.sections[section][parameter] = value
            self.save()

        except KeyError:
            raise ValueError(f"Section '{section}' or parameter '{parameter}' not found")


Config = ConfigObject(
    path=ConfigObject.getAppDataPath('config.yml'),
    defaults=ConfigObject.getLocalPath('config.yml'),
)

if Config.General['debug']:
    Path(Config.getAppDataPath(Config.General['debug_path'])).mkdir(parents=True, exist_ok=True)

import os


class ConfigObject:
    def __init__(self, path: str):
        self.path = path
        self.sections = yaml.safe_load(open(path, encoding='utf-8'))

    def __getattribute__(self, name: str):
        if name in ('sections', 'save', 'display', 'modify', 'path', 'getSelfPath', 'getLocalPath', 'overrides', 'apply_overrides', 'set_default'):
            return super().__getattribute__(name)
        else:
            return self.sections[name]

    @staticmethod
    def getSelfPath(*elts):
        return os.path.join(os.path.dirname(__file__), *elts)

    @staticmethod
    def getLocalPath(*elts):
        return ConfigObject.getSelfPath(*elts)

    def display(self):
        result = ['Configuration File : ' + self.path]
        for section in self.sections:
            result.append(f'[{section}]')
            for option in self.sections[section]:
                result.append(f'  {option} : {self.sections[section][option]}')
        return '\n'.join(result)

    def save(self):
        with open(self.path, 'w', encoding='utf-8') as f:
            yaml.dump(self.sections, f, default_flow_style=False, encoding='utf-8', allow_unicode=True)

    def modify(self, section, parameter, value):
        try:
            self.sections[section][parameter] = value
        except KeyError:
            raise ValueError(f"Section '{section}' or parameter '{parameter}' not found")

    def apply_overrides(self, dotkeys: dict):
        """Apply individual overrides given as {'LLM.model': 'gemma4:e4b', ...}"""
        for path, value in dotkeys.items():
            section, parameter = path.split('.', 1)
            self.modify(section, parameter, value)

    def set_default(self, section, parameter, value):
        self.sections.setdefault(section, {})
        self.sections[section].setdefault(parameter, value)


import yaml  # noqa: E402

file_path = os.environ.get('FASSAAR_STANDALONE_CONFIG')
if not file_path:
    file_path = ConfigObject.getLocalPath('config.yml')

if not os.path.exists(file_path):
    file_path = ConfigObject.getLocalPath('config.yml')

Config = CONFIG = ConfigObject(path=file_path)

# ensure keys used by the pipeline always exist
Config.set_default('General', 'debug', False)
Config.set_default('General', 'debug_path', '.debug')
Config.set_default('General', 'flush_log', False)
Config.set_default('General', 'log_level', 'WARNING')
Config.set_default('LLM', 'memory_length', 5)


if __name__ == "__main__":
    print(Config.display())
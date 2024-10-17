import os
import shutil
import yaml


class ConfigObject:
    def __init__(self, path: str):
        self.path = path
        self.sections = yaml.safe_load(open(path, encoding='utf-8'))

    def __getattribute__(self, name: str):
        if name in ('sections', 'save', 'display', 'modify', 'path', 'getAppDataPath', 'getLocalPath', 'getRule'):
            return super().__getattribute__(name)
        else:
            return self.sections[name]

    @staticmethod
    def getAppDataPath(*elts):
        folder = os.path.join(os.getenv('LOCALAPPDATA'), 'Fassaar')
        if not os.path.exists(folder):
            os.mkdir(folder)

        return os.path.join(folder, *elts)
    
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


file_path = ConfigObject.getAppDataPath("config.yml")
if not os.path.exists(file_path):
    # shutil.copy(ConfigObject.getLocalPath('src', 'config.yml'), file_path)
    file_path = ConfigObject.getLocalPath("config.yml")


Config = ConfigObject(path=file_path)

if __name__ == "__main__":
    # print(Config.display())
    print(Config.General['debug'])

    Config.modify('General', 'debug', 1)
    import json
    print(json.dumps(Config.sections, indent=2))

elif Config.General['debug']:
    import os
    try:
        os.mkdir(Config.General['debug_path'])
    except FileExistsError:
        pass

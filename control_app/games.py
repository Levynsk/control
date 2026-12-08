"""Persistência e reconstrução de jogos adicionados manualmente."""

from pathlib import Path
from uuid import uuid4


def custom_record(name, executable):
    return 'custom-' + uuid4().hex, {'name': name, 'executable': executable}


def custom_game(factory, appid, record, config_dir):
    directory = Path(record['executable']).parent
    game = factory(appid, record['name'], directory.name, '')
    game.path = str(directory)
    game.prefix = str(config_dir / 'compatdata' / appid)
    game.source = 'custom'
    return game

"""Instalação sob demanda do Obscura oficial e execução da CLI."""

import hashlib
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
import threading
import zipfile
from pathlib import Path
from urllib.request import urlopen

VERSION = 'v0.2.8'
RELEASE = f'https://github.com/h4ckf0r0day/obscura/releases/download/{VERSION}/'
ASSETS = {
    ('Windows', 'x86_64'): ('obscura-x86_64-windows-no-render-stealth.zip',
                            '6e50a9cfca494f6720390edecc9648f51afafe7964a2eb8f62ab7002f3248378'),
    ('Linux', 'x86_64'): ('obscura-x86_64-linux-no-render-stealth.tar.gz',
                          '0779a1ad44ba25b0ccc7ba5288a77411ccd21f38aa35dfa8c534a0767ac78ac2'),
    ('Linux', 'aarch64'): ('obscura-aarch64-linux-no-render-stealth.tar.gz',
                           'a5ec390a9ec1b54e5b8b497c6a1b6609087a318c21b5cc3b4df9bb8276092cce'),
}
LOCK = threading.Lock()
MAX_ARCHIVE = 64 * 1024 * 1024
MAX_BINARY = 256 * 1024 * 1024


def extract_binary(archive, output, zipped):
    if zipped:
        with zipfile.ZipFile(archive) as source:
            item = next((i for i in source.infolist() if not i.is_dir()
                         and Path(i.filename).name == 'obscura.exe'), None)
            if item is None or item.file_size > MAX_BINARY:
                raise ValueError('Executável do Obscura ausente ou inválido no pacote.')
            with source.open(item) as binary, output.open('wb') as dest:
                shutil.copyfileobj(binary, dest)
    else:
        with tarfile.open(archive, 'r:gz') as source:
            item = next((i for i in source if i.isfile() and Path(i.name).name == 'obscura'), None)
            if item is None or item.size > MAX_BINARY:
                raise ValueError('Executável do Obscura ausente ou inválido no pacote.')
            with source.extractfile(item) as binary, output.open('wb') as dest:
                shutil.copyfileobj(binary, dest)
        output.chmod(0o700)


def ensure_engine():
    system, arch = platform.system(), platform.machine().lower()
    arch = {'amd64': 'x86_64', 'arm64': 'aarch64'}.get(arch, arch)
    if (system, arch) not in ASSETS:
        raise OSError(f'O Obscura não oferece um pacote suportado pelo Control para {system} {arch}.')
    name, expected = ASSETS[system, arch]
    cache = (os.environ.get('LOCALAPPDATA') if system == 'Windows'
             else os.environ.get('XDG_CACHE_HOME')) or str(Path.home() / '.cache')
    directory = Path(cache) / 'control' / 'obscura' / VERSION / f'{system}-{arch}'
    exe = directory / ('obscura.exe' if system == 'Windows' else 'obscura')
    with LOCK:
        if exe.is_file():
            return exe
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            archive = Path(tmp) / name
            digest = hashlib.sha256()
            size = 0
            with urlopen(RELEASE + name, timeout=30) as response, archive.open('wb') as dest:
                while chunk := response.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_ARCHIVE:
                        raise ValueError('Pacote do Obscura maior que o esperado.')
                    digest.update(chunk)
                    dest.write(chunk)
            if digest.hexdigest() != expected:
                raise ValueError('Falha ao verificar o SHA-256 do Obscura. O motor não foi instalado.')
            binary = Path(tmp) / exe.name
            extract_binary(archive, binary, name.endswith('.zip'))
            binary.replace(exe)
    return exe


def fetch(url, limit):
    exe = ensure_engine()
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / 'response'
        cmd = [str(exe), 'fetch', url, '--stealth', '--quiet', '--timeout', '25',
               '--dump', 'original', '--output', str(output)]
        try:
            subprocess.run(cmd, check=True, timeout=40, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except (subprocess.SubprocessError, OSError) as exc:
            raise OSError('O Obscura não conseguiu acessar a página. Tente abrir no navegador.') from exc
        if not output.is_file():
            raise OSError('O Obscura não retornou conteúdo. Tente abrir no navegador.')
        with output.open('rb') as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError('A resposta excede o limite de tamanho.')
        return data

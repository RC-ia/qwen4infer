#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ollama_tunnel.py
================

Instala automaticamente o Cloudflare Tunnel (cloudflared) e o Ollama,
sobe o servidor do Ollama, baixa um modelo e expõe a API publicamente
através de um túnel rápido do Cloudflare — tudo em paralelo.

Requisitos:
    - Python 3.8+ (somente biblioteca padrão, nada a instalar)
    - Internet

Uso:
    python ollama_tunnel.py
    python ollama_tunnel.py --modelo qwen2.5:7b
    python ollama_tunnel.py --modelo llama3.2 --porta 11434

Ao final, o script imprime a URL pública (algo como
https://palavras-aleatorias.trycloudflare.com) e continua rodando
até você pressionar Ctrl+C.
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

# --------------------------------------------------------------------------
# Utilidades
# --------------------------------------------------------------------------

SO = platform.system()                    # "Windows" | "Linux" | "Darwin"
ARQ = Path(__file__).resolve().parent     # pasta deste script
URL_TUNEL = re.compile(r"https://[a-z0-9\-]+\.trycloudflare\.com")


def log(mensagem: str) -> None:
    """Imprime uma linha com prefixo [setup]."""
    print(f"[setup] {mensagem}", flush=True)


def comando_existe(nome: str) -> bool:
    """Retorna True se o executável está no PATH."""
    return shutil.which(nome) is not None


def _flags() -> int:
    """No Windows, evita abrir janelas extras de console."""
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def download(url: str, destino: Path) -> None:
    """Baixa `url` para `destino` mostrando o progresso."""
    log(f"Baixando: {url}")
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_name(destino.name + ".tmp")

    def reporthook(blocos: int, tam_bloco: int, total: int) -> None:
        if total > 0:
            pct = min(100.0, blocos * tam_bloco * 100.0 / total)
            sys.stdout.write(f"\r  [{pct:5.1f}%] {destino.name}   ")
            sys.stdout.flush()

    urllib.request.urlretrieve(url, tmp, reporthook)
    sys.stdout.write("\n")
    tmp.replace(destino)
    log(f"Salvo em: {destino}")


# --------------------------------------------------------------------------
# Instalação do cloudflared (Cloudflare Tunnel)
# --------------------------------------------------------------------------

def instala_cloudflared() -> str:
    """Garante que o cloudflared existe e devolve o caminho do executável."""
    if comando_existe("cloudflared"):
        log("cloudflared já está instalado (no PATH).")
        return "cloudflared"

    base = "https://github.com/cloudflare/cloudflared/releases/latest/download"
    destino = ARQ / ("cloudflared.exe" if SO == "Windows" else "cloudflared")

    if SO == "Windows":
        download(f"{base}/cloudflared-windows-amd64.exe", destino)
    elif SO == "Linux":
        maquina = platform.machine().lower()
        if maquina in ("x86_64", "amd64"):
            arq = "amd64"
        elif maquina in ("aarch64", "arm64"):
            arq = "arm64"
        else:
            arq = "arm"
        download(f"{base}/cloudflared-linux-{arq}", destino)
        destino.chmod(0o755)
    elif SO == "Darwin":
        arq = "arm64" if platform.machine().lower() == "arm64" else "amd64"
        tgz = ARQ / f"cloudflared-darwin-{arq}.tgz"
        download(f"{base}/cloudflared-darwin-{arq}.tgz", tgz)
        with tarfile.open(tgz, "r:gz") as tf:
            destino.write_bytes(tf.extractfile("cloudflared").read())
        destino.chmod(0o755)
    else:
        raise RuntimeError(f"Sistema não suportado: {SO}")

    log(f"cloudflared instalado em: {destino}")
    return str(destino)


# --------------------------------------------------------------------------
# Instalação do Ollama
# --------------------------------------------------------------------------

def _caminhos_ollama_conhecidos() -> list:
    """Locais onde o executável do Ollama costuma ficar."""
    if SO == "Windows":
        return [
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
            Path(os.environ.get("PROGRAMFILES", "")) / "Ollama" / "ollama.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Ollama" / "ollama.exe",
        ]
    if SO == "Darwin":
        return [
            Path("/Applications/Ollama.app/Contents/Resources/ollama"),
            Path.home() / "Applications" / "Ollama.app" / "Contents" / "Resources" / "ollama",
        ]
    return [Path("/usr/local/bin/ollama"), Path("/usr/bin/ollama")]


def _procura_ollama() -> str | None:
    for p in _caminhos_ollama_conhecidos():
        if p.is_file():
            log(f"Ollama encontrado em: {p}")
            return str(p)
    return None


def instala_ollama() -> str:
    """Garante que o Ollama existe e devolve o caminho do executável."""
    if comando_existe("ollama"):
        return "ollama"

    achado = _procura_ollama()
    if achado:
        return achado

    log("Ollama não encontrado. Iniciando instalação...")

    if SO == "Windows":
        instalador = ARQ / "OllamaSetup.exe"
        download("https://ollama.com/download/OllamaSetup.exe", instalador)
        log("Executando o instalador (modo silencioso)...")
        subprocess.run([str(instalador), "/VERYSILENT", "/NORESTART"], check=False)
        achado = _procura_ollama()
        if achado:
            # adiciona a pasta ao PATH desta sessão
            os.environ["PATH"] = str(Path(achado).parent) + os.pathsep + os.environ.get("PATH", "")
            return achado
        raise RuntimeError("Instalação terminou, mas o executável não foi encontrado.")

    if SO == "Linux":
        if comando_existe("curl"):
            subprocess.run("curl -fsSL https://ollama.com/install.sh | sh", shell=True, check=False)
        else:
            script = ARQ / "install_ollama.sh"
            urllib.request.urlretrieve("https://ollama.com/install.sh", script)
            subprocess.run(["bash", str(script)], check=False)
        achado = _procura_ollama()
        if achado:
            return achado
        raise RuntimeError("Instalação terminou, mas o executável não foi encontrado.")

    # macOS
    zip_path = ARQ / "Ollama-darwin.zip"
    download("https://ollama.com/download/Ollama-darwin.zip", zip_path)
    destino_app = Path("/Applications")
    if not destino_app.exists() or not os.access(destino_app, os.W_OK):
        destino_app = Path.home() / "Applications"
        destino_app.mkdir(parents=True, exist_ok=True)
    log(f"Extraindo para {destino_app}...")
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(destino_app)
    achado = _procura_ollama()
    if achado:
        return achado
    raise RuntimeError("Extração terminou, mas o executável não foi encontrado.")


# --------------------------------------------------------------------------
# Servidor do Ollama
# --------------------------------------------------------------------------

def api_ok(porta: int) -> bool:
    """Verifica se a API do Ollama está respondendo."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{porta}/api/version", timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def espera_api(porta: int, timeout: float) -> bool:
    log(f"Aguardando o Ollama responder na porta {porta}...")
    limite = time.time() + timeout
    while time.time() < limite:
        if api_ok(porta):
            log("Ollama respondendo.")
            return True
        time.sleep(1)
    return False


# --------------------------------------------------------------------------
# Tarefas em paralelo: baixar modelo + abrir túnel
# --------------------------------------------------------------------------

def baixa_modelo(ollama: str, modelo: str, resultado: dict) -> None:
    log(f"Baixando o modelo '{modelo}' (pode levar alguns minutos)...")
    try:
        proc = subprocess.run([ollama, "pull", modelo])
        resultado["modelo_ok"] = proc.returncode == 0
    except Exception as e:  # noqa: BLE001
        resultado["modelo_ok"] = False
        resultado["modelo_erro"] = str(e)


def inicia_tunnel(cloudflared: str, porta: int, resultado: dict, estado: dict) -> None:
    cmd = [cloudflared, "tunnel", "--url", f"http://localhost:{porta}"]
    log("Iniciando o túnel rápido do Cloudflare...")
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_flags(),
    )
    estado["tunel"] = proc
    for linha in proc.stdout:
        print(linha.rstrip(), flush=True)
        m = URL_TUNEL.search(linha)
        if m and "url" not in resultado:
            resultado["url"] = m.group(0)
            log(f"TÚNEL PRONTO: {m.group(0)}")


# --------------------------------------------------------------------------
# Programa principal
# --------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(
        description="Instala Cloudflare Tunnel + Ollama, sobe o servidor, "
                    "baixa um modelo e expõe a API via túnel."
    )
    parser.add_argument("--modelo", default="llama3.2:3b",
                        help="modelo do Ollama para baixar (padrão: llama3.2:3b)")
    parser.add_argument("--porta", type=int, default=11434,
                        help="porta do Ollama (padrão: 11434)")
    args = parser.parse_args()

    log(f"Sistema detectado: {SO}")

    cloudflared = instala_cloudflared()
    ollama = instala_ollama()

    estado: dict = {}

    # 1) servidor do Ollama
    if not espera_api(args.porta, timeout=10):
        log("Iniciando 'ollama serve'...")
        serve = subprocess.Popen(
            [ollama, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_flags(),
        )
        estado["serve"] = serve
        if not espera_api(args.porta, timeout=90):
            log("ERRO: o Ollama não respondeu a tempo. Verifique se a porta está livre.")
            return 1
    else:
        log("O Ollama já estava rodando; não iniciei um novo servidor.")

    # 2) modelo + túnel, ao mesmo tempo
    resultado: dict = {}
    t_modelo = threading.Thread(
        target=baixa_modelo, args=(ollama, args.modelo, resultado), daemon=True
    )
    t_tunnel = threading.Thread(
        target=inicia_tunnel, args=(cloudflared, args.porta, resultado, estado), daemon=True
    )
    t_modelo.start()
    t_tunnel.start()

    try:
        # espera a URL do túnel (no máx. 2 minutos)
        limite = time.time() + 120
        while "url" not in resultado and t_tunnel.is_alive() and time.time() < limite:
            time.sleep(0.5)

        url = resultado.get("url")
        if url:
            print()
            log("=" * 62)
            log(f"  API pública:       {url}")
            log(f"  Endpoint generate: {url}/api/generate")
            log(f"  Compatível OpenAI: {url}/v1/chat/completions")
            log("=" * 62)
            exemplo = (
                f"curl {url}/api/generate "
                f"-d '{{\"model\": \"{args.modelo}\", \"prompt\": \"Olá, tudo bem?\"}}'"
            )
            log("Exemplo de uso:")
            print(" ", exemplo)
            print()
        else:
            log("AVISO: não capturei a URL do túnel. Veja os logs acima.")

        # espera o download do modelo terminar
        t_modelo.join()
        if resultado.get("modelo_ok"):
            log(f"Modelo '{args.modelo}' baixado com sucesso.")
        else:
            log(f"AVISO: falha ao baixar o modelo '{args.modelo}'.")

        log("Tudo rodando! Pressione Ctrl+C para parar o túnel e o servidor.")
        while True:
            time.sleep(1)
            tun = estado.get("tunel")
            if tun is not None and tun.poll() is not None:
                log("AVISO: o processo do túnel terminou. Encerrando.")
                break

    except KeyboardInterrupt:
        log("Interrompido pelo usuário.")
    finally:
        log("Encerrando processos...")
        tun = estado.get("tunel")
        if tun is not None and tun.poll() is None:
            tun.terminate()
        serve = estado.get("serve")
        if serve is not None and serve.poll() is None:
            serve.terminate()

    return 0


if __name__ == "__main__":
    sys.exit(main())
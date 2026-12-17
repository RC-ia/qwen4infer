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
    # modelo do catálogo do Ollama:
    python ollama_tunnel.py
    python ollama_tunnel.py --modelo qwen2.5:7b

    # modelo GGUF do Hugging Face (baixa o .gguf e registra no Ollama):
    python ollama_tunnel.py --hf AtomicChat/Qwen4-35B-A3B-Uncensored-GGUF --quant Q4_K_M

    # arquivo específico dentro do repo:
    python ollama_tunnel.py --hf usuario/repo --arquivo-hf pasta/modelo.gguf --nome meu-modelo

    # salvando em outro disco/pasta (download E armazenamento do Ollama):
    python ollama_tunnel.py --hf AtomicChat/Qwen4-35B-A3B-Uncensored-GGUF --pasta D:\modelos --ollama-models D:\ollama

Ao final, o script imprime a URL pública (algo como
https://palavras-aleatorias.trycloudflare.com) e continua rodando
até você pressionar Ctrl+C.

Obs.: downloads do Hugging Face podem ser retomados — se a conexão
cair no meio, é só rodar o script de novo.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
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


def origem_externa_bloqueada(porta: int) -> bool:
    """Testa se o Ollama devolve 403 para requisições com Origin externo.

    O Ollama só aceita, por padrão, Origin de localhost. Ao chamar a API pela
    URL do túnel Cloudflare, o navegador envia Origin: https://xxx.trycloudflare.com
    e o cloudflared repassa o cabeçalho — daí o erro 403. A correção é iniciar
    o servidor com OLLAMA_ORIGINS=*.
    """
    req = urllib.request.Request(
        f"http://127.0.0.1:{porta}/api/version",
        headers={"Origin": "https://teste.trycloudflare.com"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5):
            return False
    except urllib.error.HTTPError as e:
        return e.code == 403
    except Exception:
        return False


def testa_tunnel(url: str):
    """Teste best-effort da URL pública sem cabeçalho Origin.

    Devolve None se está OK, ou uma descrição do problema.
    """
    try:
        req = urllib.request.Request(
            url.rstrip("/") + "/api/version",
            headers={"User-Agent": "ollama_tunnel.py"},
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            return None if r.status == 200 else f"HTTP {r.status}"
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}"
    except Exception as e:  # noqa: BLE001
        return str(e)


# --------------------------------------------------------------------------
# Modelos do Hugging Face (GGUF)
# --------------------------------------------------------------------------

def lista_arquivos_hf(repo: str) -> list:
    """Lista os arquivos de um repo do Hugging Face: [(caminho, tamanho), ...]."""
    url = f"https://huggingface.co/api/models/{repo}/tree/main?recursive=true"
    with urllib.request.urlopen(url, timeout=60) as r:
        dados = json.load(r)
    arquivos = []
    for e in dados:
        if e.get("type") != "file":
            continue
        tam = (e.get("lfs") or {}).get("size") or e.get("size") or 0
        arquivos.append((e["path"], int(tam)))
    return arquivos


def resolve_arquivo_hf(repo: str, quant: str, arquivo_hf: str | None) -> tuple:
    """Descobre qual arquivo GGUF baixar. Devolve (caminho, tamanho).

    Prefere arquivos ÚNICOS (o Ollama não suporta GGUF dividido em shards).
    """
    arquivos = lista_arquivos_hf(repo)

    if arquivo_hf:
        for caminho, tam in arquivos:
            if caminho == arquivo_hf or caminho.endswith("/" + arquivo_hf):
                return caminho, tam
        raise RuntimeError(f"Arquivo '{arquivo_hf}' não encontrado no repo '{repo}'.")

    q = quant.upper().replace("_", "").replace("-", "")
    simples: list = []
    divididos: list = []
    for caminho, tam in arquivos:
        nome = caminho.lower()
        if not nome.endswith(".gguf") or "mmproj" in nome or "lora" in nome:
            continue
        if q in nome.upper().replace("_", "").replace("-", ""):
            if "-0000" in nome and "-of-0000" in nome:
                divididos.append((caminho, tam))
            else:
                simples.append((caminho, tam))

    if simples:
        simples.sort(key=lambda x: len(x[0]))
        return simples[0]

    if divididos:
        nomes = "\n  ".join(c for c, _ in divididos)
        raise RuntimeError(
            f"Só existem shards divididos para '{quant}' neste repo:\n  {nomes}\n"
            "O Ollama não suporta GGUF dividido em partes. Use o llama.cpp "
            "(abrindo o shard 1) ou escolha outra quantização com arquivo único."
        )

    raise RuntimeError(
        f"Nenhum GGUF com '{quant}' encontrado no repo '{repo}'. "
        "Use --arquivo-hf para indicar o arquivo exato."
    )


def baixa_com_resume(url: str, destino: Path, tamanho_esperado: int = 0) -> None:
    """Baixa um arquivo grande com suporte a continuar download interrompido."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    existente = destino.stat().st_size if destino.exists() else 0

    req = urllib.request.Request(url, headers={"User-Agent": "ollama_tunnel.py"})
    if existente > 0:
        req.add_header("Range", f"bytes={existente}-")
        log(f"Retomando download a partir de {existente / 1e9:.2f} GB...")

    try:
        r = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        if e.code == 416 and existente > 0:
            log("Arquivo já está completo; pulando download.")
            return
        raise

    with r:
        if existente > 0 and r.status == 206:
            modo, base = "ab", existente
        else:
            modo, base = "wb", 0
        total = base + int(r.headers.get("Content-Length") or 0)

        lido = base
        ultimo = 0.0
        with open(destino, modo) as f:
            while True:
                bloco = r.read(4 * 1024 * 1024)
                if not bloco:
                    break
                f.write(bloco)
                lido += len(bloco)
                agora = time.time()
                if agora - ultimo >= 1.0:
                    ultimo = agora
                    pct = lido * 100.0 / total if total else 0.0
                    sys.stdout.write(f"\r  [{pct:5.1f}%] {lido / 1e9:.2f} / {total / 1e9:.2f} GB   ")
                    sys.stdout.flush()
        sys.stdout.write("\n")

    final = destino.stat().st_size
    if tamanho_esperado and final < tamanho_esperado:
        raise RuntimeError(
            f"Download incompleto: {final:,} de {tamanho_esperado:,} bytes. "
            "Rode o script de novo para continuar de onde parou."
        )


def _prepara_modelo_hf(ollama: str, args, resultado: dict) -> None:
    repo = args.hf
    log(f"Consultando o Hugging Face: {repo}")
    caminho, tam = resolve_arquivo_hf(repo, args.quant, args.arquivo_hf)
    log(f"Arquivo escolhido: {caminho} ({tam / 1e9:.2f} GB)")

    nome_local = args.nome or Path(repo).name.lower()
    nome_local = re.sub(r"[^a-z0-9._-]", "-", nome_local)
    resultado["nome_final"] = nome_local

    url = f"https://huggingface.co/{repo}/resolve/main/{caminho}"
    pasta = Path(args.pasta).expanduser().resolve() if args.pasta else ARQ / "modelos"
    destino = pasta / Path(caminho).name
    baixa_com_resume(url, destino, tam)
    log(f"GGUF baixado em: {destino}")

    modelfile = ARQ / "Modelfile"
    caminho_slash = str(destino).replace(chr(92), "/")  # barras normais no Windows
    conteudo = f'FROM "{caminho_slash}"\n'
    if args.ctx:
        conteudo += f"PARAMETER num_ctx {args.ctx}\n"
    modelfile.write_text(conteudo, encoding="utf-8")

    log(f"Criando o modelo '{nome_local}' no Ollama (pode demorar)...")
    proc = subprocess.run([ollama, "create", nome_local, "-f", str(modelfile)])
    if proc.returncode != 0:
        raise RuntimeError(
            "'ollama create' falhou. Se o erro mencionar arquitetura desconhecida, "
            "atualize o Ollama para a versão mais recente."
        )
    log(f"Modelo '{nome_local}' criado. Arquivo fonte: {destino}")
    log("(O Ollama guarda cópias próprias em OLLAMA_MODELS; a pasta de download")
    log(" pode ser limpa depois de testar o modelo, se precisar de espaço.)")
    resultado["modelo_ok"] = True
    resultado["nome_final"] = nome_local


# --------------------------------------------------------------------------
# Tarefas em paralelo: baixar modelo + abrir túnel
# --------------------------------------------------------------------------

def baixa_modelo(ollama: str, args, resultado: dict) -> None:
    """Baixa o modelo: do catálogo do Ollama (pull) ou do Hugging Face."""
    try:
        if args.hf:
            _prepara_modelo_hf(ollama, args, resultado)
        else:
            log(f"Baixando o modelo '{args.modelo}' (pode levar alguns minutos)...")
            proc = subprocess.run([ollama, "pull", args.modelo])
            resultado["modelo_ok"] = proc.returncode == 0
            resultado["nome_final"] = args.modelo
    except Exception as e:  # noqa: BLE001
        resultado["modelo_ok"] = False
        resultado["modelo_erro"] = str(e)
        log(f"Erro no download do modelo: {e}")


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
    parser.add_argument("--hf", metavar="REPO", default=None,
                        help="baixa um GGUF do Hugging Face em vez do catálogo "
                             "do Ollama (ex.: AtomicChat/Qwen4-35B-A3B-Uncensored-GGUF)")
    parser.add_argument("--quant", default="Q4_K_M",
                        help="quantização procurada no repo HF (padrão: Q4_K_M)")
    parser.add_argument("--arquivo-hf", default=None,
                        help="caminho exato do arquivo GGUF dentro do repo (ignora --quant)")
    parser.add_argument("--nome", default=None,
                        help="nome do modelo no Ollama (padrão: derivado do repo)")
    parser.add_argument("--ctx", type=int, default=4096,
                        help="janela de contexto num_ctx do Modelfile (padrão: 4096)")
    parser.add_argument("--pasta", default=None,
                        help="pasta onde salvar o arquivo GGUF baixado do Hugging Face "
                             "(padrão: ./modelos; não afeta --modelo, que vai para o "
                             "armazenamento do Ollama)")
    parser.add_argument("--ollama-models", default=None,
                        help="pasta onde o Ollama guarda os modelos (OLLAMA_MODELS); "
                             "só vale quando o script inicia o servidor")
    args = parser.parse_args()

    log(f"Sistema detectado: {SO}")

    cloudflared = instala_cloudflared()
    ollama = instala_ollama()

    estado: dict = {}

    # 1) servidor do Ollama
    if not espera_api(args.porta, timeout=10):
        log("Iniciando 'ollama serve'...")
        env = dict(os.environ)
        env["OLLAMA_ORIGINS"] = "*"  # permite chamadas cross-origin (navegador via túnel)
        if args.ollama_models:
            pasta_ollama = Path(args.ollama_models).expanduser().resolve()
            pasta_ollama.mkdir(parents=True, exist_ok=True)
            env["OLLAMA_MODELS"] = str(pasta_ollama)
            log(f"Armazenamento do Ollama: {pasta_ollama}")
        serve = subprocess.Popen(
            [ollama, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            creationflags=_flags(),
        )
        estado["serve"] = serve
        if not espera_api(args.porta, timeout=90):
            log("ERRO: o Ollama não respondeu a tempo. Verifique se a porta está livre.")
            return 1
    else:
        log("O Ollama já estava rodando; não iniciei um novo servidor.")
        if args.ollama_models:
            log("AVISO: --ollama-models só tem efeito quando o script inicia o servidor.")
            log("Para mover o armazenamento do Ollama em execução, defina a variável de")
            log("ambiente OLLAMA_MODELS e reinicie o Ollama.")

    # 1b) diagnóstico: o Ollama bloqueia chamadas com Origin externo (erro 403)?
    if origem_externa_bloqueada(args.porta):
        log("")
        log("AVISO: o Ollama está devolvendo 403 para requisições com o cabeçalho")
        log("'Origin' de fora de localhost — é isso que causa o erro ao chamar a API")
        log("pela URL do túnel usando navegador/fetch.")
        if "serve" in estado:
            log("Este script iniciou o servidor com OLLAMA_ORIGINS=*, então isso não")
            log("deveria acontecer. Reinicie o script se o erro persistir.")
        else:
            log("O servidor atual foi iniciado sem OLLAMA_ORIGINS (provavelmente pelo")
            log("app do Ollama). Para corrigir, no PowerShell:")
            log('  [Environment]::SetEnvironmentVariable("OLLAMA_ORIGINS", "*", "User")')
            log("Depois feche o Ollama (ícone da bandeja) e rode este script de novo.")
        log("")

    # 2) modelo + túnel, ao mesmo tempo
    resultado: dict = {}
    t_modelo = threading.Thread(
        target=baixa_modelo, args=(ollama, args, resultado), daemon=True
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
        nome_final = resultado.get("nome_final", args.modelo)
        if url:
            print()
            log("=" * 62)
            log(f"  API pública:       {url}")
            log(f"  Endpoint generate: {url}/api/generate")
            log(f"  Compatível OpenAI: {url}/v1/chat/completions")
            log("=" * 62)
            exemplo = (
                f"curl {url}/api/generate "
                f"-d '{{\"model\": \"{nome_final}\", \"prompt\": \"Olá, tudo bem?\"}}'"
            )
            log("Exemplo de uso:")
            print(" ", exemplo)
            print()

            # teste best-effort da URL pública (requisição sem Origin)
            time.sleep(2)
            problema = testa_tunnel(url)
            if problema is None:
                log("Teste via túnel: OK (chamadas sem Origin passam).")
            else:
                log(f"Aviso: teste via túnel falhou ({problema}). Lembre-se que a URL")
                log("muda a cada execução — use a desta execução.")
        else:
            log("AVISO: não capturei a URL do túnel. Veja os logs acima.")

        # espera o download do modelo terminar
        t_modelo.join()
        nome_final = resultado.get("nome_final", args.modelo)
        if resultado.get("modelo_ok"):
            log(f"Modelo '{nome_final}' pronto para uso.")
        else:
            log(f"AVISO: falha ao baixar o modelo '{nome_final}'.")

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
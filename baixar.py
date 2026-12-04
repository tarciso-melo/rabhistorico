"""PASSO 1 — Baixa os arquivos mensais do RAB histórico.

- Lê a listagem da pasta da ANAC e escolhe UM arquivo por mês
  (preferência: csv > json > xls).
- Só baixa o que é novo ou o que a ANAC republicou (tamanho/data mudaram).
- Pode ser interrompido e rodado de novo: continua de onde parou.

Uso:  py baixar.py
"""
import hashlib
import json
import re
import sys
import time
from datetime import datetime

import requests

from config import MANIFESTO, MES_INICIAL, PASTA_BRUTOS, PREFERENCIA_FORMATO, URL_BASE

CABECALHOS = {"User-Agent": "rab-historico/1.0 (uso pessoal, dados abertos)"}


def ler_listagem():
    """Retorna {mes: {"arquivo", "formato", "data_servidor", "tamanho"}} com o melhor arquivo de cada mês."""
    resp = requests.get(URL_BASE, headers=CABECALHOS, timeout=60)
    resp.raise_for_status()
    padrao = re.compile(
        r'href="((\d{4}-\d{2})\.(csv|json|xls))"[^>]*>[^<]*</a>\s+(\S+\s+\S+)\s+(\d+)',
        re.IGNORECASE,
    )
    candidatos = {}
    for arquivo, mes, formato, data_srv, tamanho in padrao.findall(resp.text):
        formato = formato.lower()
        if mes < MES_INICIAL:
            continue
        candidatos.setdefault(mes, []).append(
            {"arquivo": arquivo, "formato": formato, "data_servidor": data_srv, "tamanho": int(tamanho)}
        )
    if not candidatos:
        raise RuntimeError("Não encontrei nenhum arquivo na listagem. O site mudou de formato?")

    escolhidos = {}
    for mes, lista in candidatos.items():
        lista.sort(key=lambda c: PREFERENCIA_FORMATO.index(c["formato"]))
        escolhidos[mes] = lista[0]
    return escolhidos


def carregar_manifesto():
    if MANIFESTO.exists():
        return json.loads(MANIFESTO.read_text(encoding="utf-8"))
    return {}


def salvar_manifesto(manifesto):
    MANIFESTO.parent.mkdir(parents=True, exist_ok=True)
    tmp = MANIFESTO.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifesto, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(MANIFESTO)


def baixar_arquivo(info, tentativas=4):
    """Baixa para um arquivo .part e só renomeia quando terminar e o tamanho conferir."""
    destino = PASTA_BRUTOS / info["arquivo"]
    parcial = destino.with_suffix(destino.suffix + ".part")
    for n in range(1, tentativas + 1):
        try:
            sha = hashlib.sha256()
            with requests.get(URL_BASE + info["arquivo"], headers=CABECALHOS, stream=True, timeout=120) as r:
                r.raise_for_status()
                with open(parcial, "wb") as f:
                    for bloco in r.iter_content(chunk_size=1024 * 1024):
                        f.write(bloco)
                        sha.update(bloco)
            tamanho = parcial.stat().st_size
            if tamanho != info["tamanho"]:
                raise IOError(f"tamanho baixado {tamanho} diferente do esperado {info['tamanho']}")
            parcial.replace(destino)
            return sha.hexdigest()
        except Exception as erro:  # noqa: BLE001
            print(f"   tentativa {n}/{tentativas} falhou: {erro}")
            time.sleep(5 * n)
    raise RuntimeError(f"Não consegui baixar {info['arquivo']}")


def main():
    PASTA_BRUTOS.mkdir(parents=True, exist_ok=True)
    print("Lendo a lista de arquivos da ANAC...")
    try:
        listagem = ler_listagem()
    except requests.exceptions.SSLError:
        print(
            "\nERRO de certificado SSL ao acessar o site da ANAC.\n"
            "Rode:  py -m pip install pip-system-certs   e tente de novo."
        )
        sys.exit(1)

    manifesto = carregar_manifesto()
    meses = sorted(listagem)
    print(f"Encontrados {len(meses)} meses ({meses[0]} a {meses[-1]}).")

    novos = 0
    for mes in meses:
        info = listagem[mes]
        atual = manifesto.get(mes)
        caminho = PASTA_BRUTOS / info["arquivo"]
        em_dia = (
            atual
            and atual["arquivo"] == info["arquivo"]
            and atual["tamanho"] == info["tamanho"]
            and atual["data_servidor"] == info["data_servidor"]
            and caminho.exists()
        )
        if em_dia:
            continue

        motivo = "novo" if not atual else "republicado pela ANAC"
        print(f"-> {mes}: baixando {info['arquivo']} ({info['tamanho'] / 1e6:.1f} MB, {motivo})")
        sha = baixar_arquivo(info)

        # se o arquivo escolhido para o mês mudou de formato, apaga o antigo
        if atual and atual["arquivo"] != info["arquivo"]:
            (PASTA_BRUTOS / atual["arquivo"]).unlink(missing_ok=True)

        manifesto[mes] = {**info, "sha256": sha, "baixado_em": datetime.now().isoformat(timespec="seconds")}
        salvar_manifesto(manifesto)  # salva a cada arquivo: se cair, não perde o progresso
        novos += 1
        time.sleep(1)  # gentileza com o servidor da ANAC

    print(f"\nPronto. {novos} arquivo(s) baixado(s); {len(meses) - novos} já estavam em dia.")


if __name__ == "__main__":
    main()

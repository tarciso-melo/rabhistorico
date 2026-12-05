"""PASSO 2 — Padroniza os arquivos baixados e monta o banco de dados único.

O que ele faz:
1. Lê cada arquivo mensal (aceita os vários formatos que a ANAC já usou).
2. Padroniza colunas, nomes e documentos e salva um Parquet por mês
   (só reprocessa o que mudou).
3. Recria o banco  dados/rab.duckdb  com as tabelas:
     meses              -> controle de cada mês (faltantes, duplicados, totais)
     aeronaves_mes      -> uma linha por aeronave por mês (o "retrato")
     proprietarios_mes  -> uma linha por proprietário por aeronave por mês
     historico          -> PERÍODOS de posse: quem foi dono, de quando a quando
     aeronaves          -> resumo de cada aeronave (situação mais recente)

Uso:  py processar.py
"""
import csv
import io
import json
import re
import sys
import unicodedata
from datetime import datetime

import duckdb
import pandas as pd

from config import BANCO, MANIFESTO, MES_INICIAL, PASTA_BRUTOS, PASTA_PROCESSADOS

VERSAO_PARSER = 5  # mude este número para forçar o reprocessamento de tudo
csv.field_size_limit(10_000_000)

VAZIOS = {"", "NULL", "NONE", "NAN", "INDISPONIVEL", "INDISPONÍVEL", "-"}


# ----------------------------------------------------------------------------
# Funções de limpeza
# ----------------------------------------------------------------------------
def limpar(valor):
    """Texto limpo ou None."""
    if valor is None:
        return None
    if isinstance(valor, float) and pd.isna(valor):
        return None
    texto = str(valor).strip()
    return None if texto.upper() in VAZIOS else texto


def sem_acento(texto):
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))


def normalizar_nome(nome):
    """'Hangar One Serviços Aeronáuticos Ltda.' -> 'HANGAR ONE SERVICOS AERONAUTICOS LTDA'"""
    nome = limpar(nome)
    if not nome:
        return ""
    nome = sem_acento(nome).upper()
    nome = re.sub(r"\bS\s*/\s*A\b", "SA", nome)      # S/A -> SA
    nome = re.sub(r"\bS\.\s*A\.?(?=\s|$)", "SA", nome)  # S.A. -> SA
    nome = re.sub(r"[^A-Z0-9 ]", " ", nome)
    nome = re.sub(r"\s+", " ", nome).strip()
    return "" if nome in VAZIOS else nome


def normalizar_documento(doc):
    """CNPJ/CPF só com dígitos. CPF mascarado (ex.: 169.XXX.XXX-87) vira '169XXXXXX87'."""
    doc = limpar(doc)
    if not doc:
        return None
    doc = doc.upper()
    if "X" in doc or "*" in doc:
        return re.sub(r"[^0-9X*]", "", doc)
    digitos = re.sub(r"\D", "", doc)
    if 11 < len(digitos) < 14:  # CNPJ que perdeu zeros à esquerda
        digitos = digitos.zfill(14)
    return digitos or None


def normalizar_serie(serie):
    """Número de série comparável: sem pontuação e sem zeros à esquerda."""
    serie = limpar(serie)
    if not serie:
        return ""
    serie = re.sub(r"[^A-Z0-9]", "", sem_acento(serie).upper())
    return serie.lstrip("0") or "0"


def normalizar_marca(marca):
    marca = limpar(marca)
    if not marca:
        return None
    marca = re.split(r"[;,|/]", marca)[0]
    return re.sub(r"[^A-Z0-9]", "", marca.upper()) or None


def data_iso(valor):
    """Converte as várias formas de data da ANAC para AAAA-MM-DD."""
    valor = limpar(valor)
    if not valor:
        return None
    for fmt, n in (("%Y-%m-%d", 10), ("%d/%m/%Y", 10), ("%d%m%Y", 8), ("%Y%m%d", 8)):
        try:
            return datetime.strptime(valor[:n], fmt).date().isoformat()
        except ValueError:
            continue
    return None


def numero(valor):
    valor = limpar(valor)
    if not valor:
        return None
    valor = valor.replace(" ", "")
    if "," in valor and "." in valor:
        valor = valor.replace(".", "").replace(",", ".")
    elif "," in valor:
        valor = valor.replace(",", ".")
    try:
        return float(valor)
    except ValueError:
        return None


def chave_coluna(nome):
    """'OUTROS_PROPRIETARIOS' e 'OUTROSPROPRIETARIOS' viram a mesma chave."""
    return re.sub(r"[^A-Z0-9]", "", sem_acento(str(nome)).upper())


# ----------------------------------------------------------------------------
# Leitura dos arquivos (cada época da ANAC tem um formato)
# ----------------------------------------------------------------------------
def ler_registros(caminho):
    """Devolve uma lista de dicionários com as chaves normalizadas."""
    bruto = caminho.read_bytes()

    if bruto[:4] == b"\xd0\xcf\x11\xe0":  # Excel binário de verdade (raro)
        df = pd.read_excel(io.BytesIO(bruto), dtype=str)
        if not any(chave_coluna(c) in ("MARCA", "MARCAS") for c in df.columns):
            df = pd.read_excel(io.BytesIO(bruto), dtype=str, header=1)
        return [{chave_coluna(k): v for k, v in r.items()} for r in df.to_dict("records")]

    try:
        texto = bruto.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = bruto.decode("latin-1")
    inicio = texto.lstrip()[:1]

    if inicio in "[{":  # JSON
        dados = json.loads(texto)
        if isinstance(dados, dict):
            dados = next((v for v in dados.values() if isinstance(v, list)), [])
        return [{chave_coluna(k): v for k, v in r.items()} for r in dados]

    if inicio == "<":
        raise ValueError("arquivo em HTML — formato ainda não suportado")

    # Texto separado por ';' (os .csv e os falsos .xls). A 1ª linha pode ser "Atualizado em: ..."
    linhas = texto.splitlines()
    while linhas and not re.search(r"MARCA", linhas[0], re.IGNORECASE):
        linhas.pop(0)
    if not linhas:
        raise ValueError("não encontrei a linha de cabeçalho (MARCA)")
    separador = ";" if linhas[0].count(";") >= linhas[0].count(",") else ","
    leitor = csv.DictReader(io.StringIO("\n".join(linhas)), delimiter=separador)
    return [{chave_coluna(k): v for k, v in r.items() if k is not None} for r in leitor]


def lista_json_embutida(valor):
    """Os formatos novos (2026+) trazem os proprietários como uma lista JSON dentro de um campo."""
    valor = limpar(valor)
    if not valor or not valor.startswith("["):
        return None
    for tentativa in (valor, valor.replace('/""', '"'), valor.replace('""', '"')):
        try:
            itens = json.loads(tentativa)
            if isinstance(itens, list):
                return [{chave_coluna(k): v for k, v in i.items()} for i in itens if isinstance(i, dict)]
        except (json.JSONDecodeError, AttributeError):
            continue
    # último recurso: extrai os campos com expressão regular
    itens = []
    for bloco in re.split(r"\}\s*,\s*\{", valor):
        campos = dict(
            (chave_coluna(k), v.strip())
            for k, v in re.findall(r'(NOME|DOCUMENTO|PERCENTUAL|UF)[/"\\]*\s*:\s*[/"\\]*([^"\\/]*)', bloco)
        )
        if campos:
            itens.append(campos)
    return itens or None


def dividir_nomes(texto):
    texto = limpar(texto)
    if not texto:
        return []
    return [p.strip() for p in re.split(r"[;|\n]+", texto) if limpar(p)]


def extrair_pessoas(reg, tipo):
    """tipo = 'PROPRIETARIO' ou 'OPERADOR'. Devolve lista de dicts nome/documento/uf/percentual."""
    plural = tipo + "S"
    embutida = lista_json_embutida(reg.get(plural + "JSON")) or lista_json_embutida(reg.get(plural))
    pessoas = []
    if embutida is not None:
        for i in embutida:
            pessoas.append({
                "nome": limpar(i.get("NOME")),
                "documento": normalizar_documento(i.get("DOCUMENTO")),
                "uf": limpar(i.get("UF")),
                "percentual": numero(i.get("PERCENTUAL")),
            })
    else:
        if tipo == "PROPRIETARIO":
            principal, outros = reg.get("PROPRIETARIO"), reg.get("OUTROSPROPRIETARIOS")
            doc, uf = reg.get("CPFCNPJ"), reg.get("SGUF")
        else:
            principal, outros = reg.get("NMOPERADOR"), reg.get("OUTROSOPERADORES")
            doc, uf = reg.get("CPFCGC"), None
        if limpar(principal):
            pessoas.append({"nome": limpar(principal), "documento": normalizar_documento(doc),
                            "uf": limpar(uf), "percentual": None})
        for nome in dividir_nomes(outros):
            pessoas.append({"nome": nome, "documento": None, "uf": None, "percentual": None})
    for p in pessoas:
        p["nome_norm"] = normalizar_nome(p["nome"])
    return [p for p in pessoas if p["nome_norm"]]


def chave_proprietarios(pessoas):
    """Assinatura do conjunto de donos. Ordena as PALAVRAS de todos os nomes, assim
    diferenças de separador/ordem entre formatos não geram falsas trocas de dono."""
    palavras = sorted(" ".join(p["nome_norm"] for p in pessoas).split())
    return " ".join(palavras)


def processar_mes(mes, caminho):
    registros = ler_registros(caminho)
    linhas_aeronave, linhas_donos = [], []
    for reg in registros:
        marca = normalizar_marca(reg.get("MARCA") or reg.get("MARCAS"))
        if not marca:
            continue
        fabricante = limpar(reg.get("NMFABRICANTE"))
        serie_norm = normalizar_serie(reg.get("NRSERIE"))
        fab_chave = normalizar_nome(fabricante).split(" ")[0] if fabricante else ""
        aeronave_id = f"{fab_chave}|{serie_norm}" if (fab_chave and serie_norm) else f"MARCA|{marca}"

        donos = extrair_pessoas(reg, "PROPRIETARIO")
        operadores = extrair_pessoas(reg, "OPERADOR")

        linhas_aeronave.append({
            "mes": mes,
            "marca": marca,
            "aeronave_id": aeronave_id,
            "nr_serie": limpar(reg.get("NRSERIE")),
            "fabricante": fabricante,
            "modelo": limpar(reg.get("DSMODELO")),
            "tipo_icao": limpar(reg.get("CDTIPOICAO")),
            "ano_fabricacao": limpar(reg.get("NRANOFABRICACAO")),
            "categoria": limpar(reg.get("CDCATEGORIA")),
            "proprietarios": " | ".join(p["nome"] for p in donos) or None,
            "proprietarios_docs": " | ".join(p["documento"] or "-" for p in donos) or None,
            "proprietarios_uf": " | ".join(p["uf"] or "-" for p in donos) or None,
            "chave_proprietarios": chave_proprietarios(donos),
            "qtd_proprietarios": len(donos),
            "operadores": " | ".join(p["nome"] for p in operadores) or None,
            "dt_matricula": data_iso(reg.get("DTMATRICULA")),
            "dt_cancelamento": data_iso(reg.get("DTCANC")),
            "motivo_cancelamento": limpar(reg.get("DSMOTIVOCANC")),
            "interdicao": limpar(reg.get("CDINTERDICAO")),
            "gravame": limpar(reg.get("DSGRAVAME")),
            "dt_venda": data_iso(reg.get("DTVENDA")),
            "moeda_venda": limpar(reg.get("DSMOEDA")),
            "preco_venda": numero(reg.get("NRPRECOVENDA")),
        })
        for ordem, p in enumerate(donos, start=1):
            linhas_donos.append({
                "mes": mes, "marca": marca, "aeronave_id": aeronave_id, "ordem": ordem,
                "nome": p["nome"], "nome_norm": p["nome_norm"], "documento": p["documento"],
                "uf": p["uf"], "percentual": p["percentual"],
            })
    if not linhas_aeronave:
        raise ValueError("nenhuma aeronave encontrada no arquivo")
    colunas_donos = ["mes", "marca", "aeronave_id", "ordem", "nome", "nome_norm", "documento", "uf", "percentual"]
    return pd.DataFrame(linhas_aeronave), pd.DataFrame(linhas_donos, columns=colunas_donos)


NUMERICAS = {"qtd_proprietarios": "INTEGER", "ordem": "INTEGER", "percentual": "DOUBLE", "preco_venda": "DOUBLE"}


def salvar_parquet(df, caminho):
    """Grava com tipos fixos, para todos os meses terem exatamente o mesmo esquema."""
    colunas = ", ".join(f'CAST("{c}" AS {NUMERICAS.get(c, "VARCHAR")}) AS "{c}"' for c in df.columns)
    con = duckdb.connect()
    con.register("df", df)
    con.execute(f"COPY (SELECT {colunas} FROM df) TO '{caminho.as_posix()}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    con.close()


# ----------------------------------------------------------------------------
# Montagem do banco
# ----------------------------------------------------------------------------
SQL_BANCO = """
CREATE OR REPLACE TABLE aeronaves_mes AS
    SELECT * FROM read_parquet('{proc}/*_aeronaves.parquet');
CREATE OR REPLACE TABLE proprietarios_mes AS
    SELECT * FROM read_parquet('{proc}/*_proprietarios.parquet', union_by_name = true);

-- Um mesmo aeronave_id com duas linhas no mesmo mes significa que a chave
-- fabricante+serie juntou aeronaves diferentes (ex.: 'JOSE' como fabricante de
-- varios experimentais serie 001). Nesses casos, volta a identificar pela matricula.
CREATE OR REPLACE TABLE ids_ambiguos AS
    SELECT DISTINCT aeronave_id FROM (
        SELECT aeronave_id, mes FROM aeronaves_mes GROUP BY 1, 2 HAVING count(*) > 1);
UPDATE aeronaves_mes SET aeronave_id = 'MARCA|' || marca
    WHERE aeronave_id IN (SELECT aeronave_id FROM ids_ambiguos);
UPDATE proprietarios_mes SET aeronave_id = 'MARCA|' || marca
    WHERE aeronave_id IN (SELECT aeronave_id FROM ids_ambiguos);

-- calendário completo, para enxergar os meses que a ANAC não publicou
CREATE OR REPLACE TABLE meses AS
WITH cal AS (SELECT mes FROM calendario)
SELECT c.mes,
       ctl.arquivo, ctl.sha256,
       coalesce(t.total, 0) AS total_aeronaves,
       ctl.duplicado_de,
       (t.total IS NOT NULL AND ctl.duplicado_de IS NULL) AS usar_no_historico,
       CASE WHEN t.total IS NULL THEN 'mês não publicado pela ANAC'
            WHEN ctl.duplicado_de IS NOT NULL THEN 'conteúdo idêntico a ' || ctl.duplicado_de || ' (ignorado)'
       END AS observacao
FROM cal c
LEFT JOIN (SELECT mes, count(*) AS total FROM aeronaves_mes GROUP BY mes) t USING (mes)
LEFT JOIN controle ctl USING (mes)
ORDER BY c.mes;

-- PERÍODOS DE POSSE: agrupa meses seguidos com o mesmo conjunto de proprietários
CREATE OR REPLACE TABLE historico AS
WITH base AS (
    SELECT a.* FROM aeronaves_mes a JOIN meses m USING (mes)
    WHERE m.usar_no_historico AND a.chave_proprietarios <> ''
    QUALIFY row_number() OVER (PARTITION BY a.aeronave_id, a.mes ORDER BY a.marca) = 1
),
marcado AS (
    SELECT *, CASE WHEN chave_proprietarios IS DISTINCT FROM
                        lag(chave_proprietarios) OVER (PARTITION BY aeronave_id ORDER BY mes)
                   THEN 1 ELSE 0 END AS mudou
    FROM base
),
grupos AS (
    SELECT *, CAST(sum(mudou) OVER (PARTITION BY aeronave_id ORDER BY mes ROWS UNBOUNDED PRECEDING) AS INTEGER) AS sequencia
    FROM marcado
),
periodos AS (
    SELECT aeronave_id, sequencia,
           arg_max(proprietarios, mes)       AS proprietarios,
           arg_max(proprietarios_docs, mes)  AS documentos,
           arg_max(proprietarios_uf, mes)    AS uf,
           arg_max(operadores, mes)          AS operador,
           string_agg(DISTINCT marca, ', ')  AS marcas,
           min(mes) AS primeiro_mes,
           max(mes) AS ultimo_mes,
           CAST(count(*) AS INTEGER) AS meses_observados,
           max(dt_venda)                     AS data_venda_informada,
           arg_max(preco_venda, mes)         AS preco_venda_informado,
           arg_max(moeda_venda, mes)         AS moeda_venda
    FROM grupos GROUP BY aeronave_id, sequencia
)
SELECT p.*,
       lag(ultimo_mes) OVER (PARTITION BY aeronave_id ORDER BY sequencia) AS mes_anterior_observado,
       CASE
         WHEN sequencia = 1 AND primeiro_mes = (SELECT min(mes) FROM meses WHERE usar_no_historico)
              THEN 'já era o dono no início da base (' || primeiro_mes || ')'
         WHEN sequencia = 1 THEN 'aparece pela 1ª vez em ' || primeiro_mes
         WHEN lag(ultimo_mes) OVER (PARTITION BY aeronave_id ORDER BY sequencia)
              = strftime(strptime(primeiro_mes || '-01', '%Y-%m-%d') - INTERVAL 1 MONTH, '%Y-%m')
              THEN 'transferência em ' || primeiro_mes
         ELSE 'transferência entre ' || lag(ultimo_mes) OVER (PARTITION BY aeronave_id ORDER BY sequencia)
              || ' e ' || primeiro_mes
       END AS quando_mudou,
       (ultimo_mes = (SELECT max(mes) FROM meses WHERE usar_no_historico)) AS dono_atual
FROM periodos p
ORDER BY aeronave_id, sequencia;

-- marca periodos de 1 mes que voltam ao dono anterior: quase sempre e falha
-- pontual no arquivo da ANAC daquele mes, nao uma transferencia real
CREATE OR REPLACE TABLE historico_tmp AS
SELECT *, (meses_observados = 1
           AND lag(proprietarios) OVER w IS NOT DISTINCT FROM lead(proprietarios) OVER w
           AND lag(proprietarios) OVER w IS NOT NULL) AS provavel_ruido
FROM historico
WINDOW w AS (PARTITION BY aeronave_id ORDER BY sequencia);
DROP TABLE historico;
ALTER TABLE historico_tmp RENAME TO historico;

-- RESUMO DE CADA AERONAVE (dados do último mês em que apareceu)
CREATE OR REPLACE TABLE aeronaves AS
SELECT a.aeronave_id,
       arg_max(a.marca, a.mes)          AS marca_atual,
       string_agg(DISTINCT a.marca, ', ') AS todas_as_marcas,
       arg_max(a.fabricante, a.mes)     AS fabricante,
       arg_max(a.modelo, a.mes)         AS modelo,
       arg_max(a.nr_serie, a.mes)       AS nr_serie,
       arg_max(a.ano_fabricacao, a.mes) AS ano_fabricacao,
       arg_max(a.proprietarios, a.mes)  AS proprietario_mais_recente,
       arg_max(a.dt_cancelamento, a.mes) AS dt_cancelamento,
       arg_max(a.motivo_cancelamento, a.mes) AS motivo_cancelamento,
       min(a.mes) AS primeiro_mes, max(a.mes) AS ultimo_mes,
       any_value(h.qtd) AS qtd_periodos_de_posse
FROM aeronaves_mes a
LEFT JOIN (SELECT aeronave_id, count(*) AS qtd FROM historico GROUP BY 1) h USING (aeronave_id)
GROUP BY a.aeronave_id;

CREATE INDEX IF NOT EXISTS idx_hist ON historico (aeronave_id);
CREATE INDEX IF NOT EXISTS idx_aer_marca ON aeronaves_mes (marca);
"""


def main():
    if not MANIFESTO.exists():
        print("Nenhum arquivo baixado ainda. Rode primeiro:  py baixar.py")
        sys.exit(1)
    manifesto = json.loads(MANIFESTO.read_text(encoding="utf-8"))
    PASTA_PROCESSADOS.mkdir(parents=True, exist_ok=True)
    controle_arq = PASTA_PROCESSADOS / "_controle.json"
    controle = json.loads(controle_arq.read_text(encoding="utf-8")) if controle_arq.exists() else {}

    erros = []
    for mes in sorted(manifesto):
        info = manifesto[mes]
        assinatura = f"{info['sha256']}|v{VERSAO_PARSER}"
        saida_a = PASTA_PROCESSADOS / f"{mes}_aeronaves.parquet"
        saida_p = PASTA_PROCESSADOS / f"{mes}_proprietarios.parquet"
        if controle.get(mes) == assinatura and saida_a.exists() and saida_p.exists():
            continue
        print(f"-> processando {mes} ({info['arquivo']})...", end=" ", flush=True)
        try:
            df_a, df_p = processar_mes(mes, PASTA_BRUTOS / info["arquivo"])
        except Exception as erro:  # noqa: BLE001
            print(f"ERRO: {erro}")
            erros.append((mes, str(erro)))
            continue
        salvar_parquet(df_a, saida_a)
        salvar_parquet(df_p, saida_p)
        controle[mes] = assinatura
        controle_arq.write_text(json.dumps(controle, indent=2), encoding="utf-8")
        print(f"{len(df_a):,} aeronaves".replace(",", "."))

    # meses processados que sumiram do manifesto são removidos
    for arq in PASTA_PROCESSADOS.glob("*_aeronaves.parquet"):
        if arq.name[:7] not in manifesto:
            arq.unlink()
            (PASTA_PROCESSADOS / f"{arq.name[:7]}_proprietarios.parquet").unlink(missing_ok=True)

    # detecta meses com conteúdo idêntico ao mês anterior (ex.: 2021-05 e 2021-06)
    linhas_ctl, vistos = [], {}
    for mes in sorted(manifesto):
        sha = manifesto[mes]["sha256"]
        linhas_ctl.append({"mes": mes, "arquivo": manifesto[mes]["arquivo"], "sha256": sha,
                           "duplicado_de": vistos.get(sha)})
        vistos.setdefault(sha, mes)

    print("\nMontando o banco de dados...")
    tmp = BANCO.with_suffix(".tmp.duckdb")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    con.register("controle_df", pd.DataFrame(linhas_ctl))
    con.execute("CREATE TABLE controle AS SELECT mes, arquivo, sha256, CAST(duplicado_de AS VARCHAR) AS duplicado_de FROM controle_df")
    ultimo = max(manifesto)
    calendario = pd.period_range(MES_INICIAL, ultimo, freq="M").strftime("%Y-%m")
    con.register("cal_df", pd.DataFrame({"mes": list(calendario)}))
    con.execute("CREATE TABLE calendario AS SELECT * FROM cal_df")
    con.execute(SQL_BANCO.format(proc=PASTA_PROCESSADOS.as_posix()))
    resumo = con.execute("""
        SELECT (SELECT count(*) FROM meses WHERE usar_no_historico),
               (SELECT string_agg(mes, ', ') FROM meses WHERE NOT usar_no_historico),
               (SELECT count(*) FROM aeronaves),
               (SELECT count(*) FROM historico WHERE sequencia > 1 AND NOT provavel_ruido),
               (SELECT count(*) FROM historico WHERE provavel_ruido)
    """).fetchone()
    con.close()
    try:
        tmp.replace(BANCO)
    except PermissionError:
        print("ERRO: feche o app de consulta (ou qualquer programa usando rab.duckdb) e rode de novo.")
        sys.exit(1)

    print(f"Banco pronto: {BANCO}")
    print(f"  meses usados no histórico: {resumo[0]}")
    print(f"  meses faltando/ignorados:  {resumo[1] or 'nenhum'}")
    print(f"  aeronaves distintas:       {resumo[2]:,}".replace(",", "."))
    print(f"  trocas de proprietário:    {resumo[3]:,}".replace(",", "."))
    print(f"  marcados como ruído:       {resumo[4]:,}".replace(",", "."))
    if erros:
        print("\nATENÇÃO — meses com erro (não entraram no banco):")
        for mes, msg in erros:
            print(f"  {mes}: {msg}")


if __name__ == "__main__":
    main()

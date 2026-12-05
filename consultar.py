"""PASSO 3 (opção rápida) — Consulta o histórico pelo terminal.

Exemplos:
  py consultar.py PR-ABC                 histórico de proprietários de uma matrícula
  py consultar.py PR-ABC --excel         idem, e salva um Excel na pasta "relatorios"
  py consultar.py --dono "fulano"        aeronaves que já pertenceram a um nome/CNPJ
  py consultar.py --mais-trocas          as 30 aeronaves que mais trocaram de dono
"""
import argparse
import re
import sys

import duckdb
import pandas as pd

from config import BANCO, PASTA_PROJETO

pd.set_option("display.max_columns", None)
pd.set_option("display.width", 250)
pd.set_option("display.max_colwidth", 60)


def conectar():
    if not BANCO.exists():
        print("Banco não encontrado. Rode antes:  py baixar.py   e depois   py processar.py")
        sys.exit(1)
    return duckdb.connect(str(BANCO), read_only=True)


def historico_por_marca(con, marca):
    marca = re.sub(r"[^A-Z0-9]", "", marca.upper())
    ids = [r[0] for r in con.execute(
        "SELECT DISTINCT aeronave_id FROM aeronaves_mes WHERE marca = ?", [marca]).fetchall()]
    if not ids:
        print(f"Matrícula {marca} não encontrada na base.")
        return None
    resultados = []
    for aid in ids:
        info = con.execute("SELECT * FROM aeronaves WHERE aeronave_id = ?", [aid]).df().iloc[0]
        print("\n" + "=" * 100)
        print(f"Aeronave: {info.fabricante} {info.modelo}  |  série {info.nr_serie}  |  ano {info.ano_fabricacao}")
        print(f"Matrículas usadas: {info.todas_as_marcas}  |  na base de {info.primeiro_mes} a {info.ultimo_mes}")
        if info.dt_cancelamento:
            print(f"Cancelamento: {info.dt_cancelamento} — {info.motivo_cancelamento}")
        hist = con.execute("""
            SELECT sequencia AS "#", proprietarios, documentos, uf, primeiro_mes AS desde,
                   ultimo_mes AS ate, meses_observados AS meses, quando_mudou, provavel_ruido,
                   data_venda_informada, preco_venda_informado, moeda_venda, marcas
            FROM historico WHERE aeronave_id = ? ORDER BY sequencia""", [aid]).df()
        print(hist.drop(columns=["data_venda_informada", "preco_venda_informado", "moeda_venda"])
                  .to_string(index=False))
        hist.insert(0, "aeronave", f"{info.fabricante} {info.modelo} s/n {info.nr_serie}")
        resultados.append(hist)

        # mesma série com fabricante escrito diferente pode ser a mesma aeronave
        serie = aid.split("|", 1)[1]
        parecidas = con.execute(
            "SELECT aeronave_id, marca_atual, fabricante FROM aeronaves "
            "WHERE split_part(aeronave_id, '|', 2) = ? AND aeronave_id <> ? AND ? NOT LIKE 'MARCA|%'",
            [serie, aid, aid]).fetchall()
        if parecidas:
            print("\n  Obs.: há outras aeronaves com o mesmo número de série (pode ser a mesma, com fabricante grafado diferente):")
            for p in parecidas:
                print(f"    - {p[1]} ({p[2]})")
    return pd.concat(resultados)


def buscar_dono(con, termo):
    digitos = re.sub(r"\D", "", termo)
    if len(digitos) >= 8:
        filtro, valor = "p.documento LIKE ?", f"%{digitos}%"
    else:
        from processar import normalizar_nome
        filtro, valor = "p.nome_norm LIKE ?", f"%{normalizar_nome(termo)}%"
    df = con.execute(f"""
        SELECT arg_max(p.nome, p.mes) AS nome, p.documento, arg_max(p.marca, p.mes) AS marca, a.fabricante, a.modelo,
               min(p.mes) AS desde, max(p.mes) AS ate
        FROM proprietarios_mes p JOIN aeronaves a USING (aeronave_id)
        WHERE {filtro}
        GROUP BY p.nome_norm, p.documento, p.aeronave_id, a.fabricante, a.modelo
        ORDER BY ate DESC, desde""", [valor]).df()
    print(df.to_string(index=False) if len(df) else "Nada encontrado.")
    return df


def mais_trocas(con):
    df = con.execute("""
        SELECT marca_atual, fabricante, modelo, nr_serie, ano_fabricacao,
               qtd_periodos_de_posse - 1 AS trocas_de_dono, proprietario_mais_recente
        FROM aeronaves ORDER BY trocas_de_dono DESC LIMIT 30""").df()
    print(df.to_string(index=False))
    return df


def main():
    parser = argparse.ArgumentParser(description="Consulta o histórico de proprietários do RAB")
    parser.add_argument("marca", nargs="?", help="matrícula, ex.: PR-ABC")
    parser.add_argument("--dono", help="parte do nome ou CNPJ do proprietário")
    parser.add_argument("--mais-trocas", action="store_true")
    parser.add_argument("--excel", action="store_true", help="salva o resultado em Excel")
    args = parser.parse_args()

    con = conectar()
    if args.marca:
        df, nome = historico_por_marca(con, args.marca), args.marca
    elif args.dono:
        df, nome = buscar_dono(con, args.dono), "dono_" + args.dono
    elif args.mais_trocas:
        df, nome = mais_trocas(con), "mais_trocas"
    else:
        parser.print_help()
        return

    if args.excel and df is not None and len(df):
        pasta = PASTA_PROJETO / "relatorios"
        pasta.mkdir(exist_ok=True)
        arq = pasta / (re.sub(r"[^A-Za-z0-9_-]", "_", nome) + ".xlsx")
        df.to_excel(arq, index=False)
        print(f"\nExcel salvo em: {arq}")


if __name__ == "__main__":
    main()

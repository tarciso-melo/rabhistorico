"""PASSO 3 (opção visual) — Tela de consulta no navegador.

Uso:  py -m streamlit run app.py
"""
import re

import duckdb
import streamlit as st

from config import BANCO
from processar import normalizar_nome

st.set_page_config(page_title="Histórico RAB", page_icon="✈️", layout="wide")
st.title("✈️ Histórico de proprietários — RAB/ANAC")

if not BANCO.exists():
    st.error("Banco não encontrado. Rode `py baixar.py` e depois `py processar.py`.")
    st.stop()


@st.cache_resource
def conexao():
    return duckdb.connect(str(BANCO), read_only=True)


con = conexao()
meses = con.execute("""SELECT min(mes) FILTER (usar_no_historico), max(mes) FILTER (usar_no_historico),
                              string_agg(mes, ', ') FILTER (NOT usar_no_historico) FROM meses""").fetchone()
st.caption(f"Base de {meses[0]} a {meses[1]}. Meses ausentes/ignorados: {meses[2] or 'nenhum'}.")

aba1, aba2, aba3 = st.tabs(["🔎 Por matrícula", "👤 Por proprietário", "📊 Mais trocas de dono"])

with aba1:
    marca = st.text_input("Matrícula", placeholder="PR-ABC")
    if marca:
        marca = re.sub(r"[^A-Z0-9]", "", marca.upper())
        ids = [r[0] for r in con.execute(
            "SELECT DISTINCT aeronave_id FROM aeronaves_mes WHERE marca = ?", [marca]).fetchall()]
        if not ids:
            st.warning("Matrícula não encontrada.")
        for aid in ids:
            info = con.execute("SELECT * FROM aeronaves WHERE aeronave_id = ?", [aid]).df().iloc[0]
            st.subheader(f"{info.fabricante} {info.modelo} — série {info.nr_serie} ({info.ano_fabricacao})")
            c1, c2, c3 = st.columns(3)
            c1.metric("Proprietários na base", int(info.qtd_periodos_de_posse or 0))
            c2.metric("Matrículas usadas", info.todas_as_marcas)
            c3.metric("Último mês na base", info.ultimo_mes)
            if info.dt_cancelamento:
                st.info(f"Cancelada em {info.dt_cancelamento}: {info.motivo_cancelamento}")
            hist = con.execute("""
                SELECT sequencia AS "#", proprietarios, documentos, uf, primeiro_mes AS desde,
                       ultimo_mes AS "até", meses_observados AS meses, quando_mudou, provavel_ruido,
                       data_venda_informada, preco_venda_informado, moeda_venda, operador, marcas
                FROM historico WHERE aeronave_id = ? ORDER BY sequencia""", [aid]).df()
            st.dataframe(hist, hide_index=True, width="stretch")
            st.download_button("Baixar CSV", hist.to_csv(index=False, sep=";").encode("utf-8-sig"),
                               f"historico_{marca}.csv", key=aid)

with aba2:
    termo = st.text_input("Nome ou CNPJ (parte)")
    if termo and len(termo) >= 3:
        digitos = re.sub(r"\D", "", termo)
        if len(digitos) >= 8:
            filtro, valor = "p.documento LIKE ?", f"%{digitos}%"
        else:
            filtro, valor = "p.nome_norm LIKE ?", f"%{normalizar_nome(termo)}%"
        df = con.execute(f"""
            SELECT arg_max(p.nome, p.mes) AS nome, p.documento, arg_max(p.marca, p.mes) AS matricula, a.fabricante, a.modelo,
                   min(p.mes) AS desde, max(p.mes) AS "até"
            FROM proprietarios_mes p JOIN aeronaves a USING (aeronave_id)
            WHERE {filtro}
            GROUP BY p.nome_norm, p.documento, p.aeronave_id, a.fabricante, a.modelo
            ORDER BY "até" DESC LIMIT 2000""", [valor]).df()
        st.write(f"{len(df)} resultado(s)")
        st.dataframe(df, hide_index=True, width="stretch")

with aba3:
    df = con.execute("""
        SELECT marca_atual AS matricula, fabricante, modelo, nr_serie, ano_fabricacao,
               qtd_periodos_de_posse - 1 AS trocas_de_dono, proprietario_mais_recente
        FROM aeronaves ORDER BY trocas_de_dono DESC LIMIT 200""").df()
    st.dataframe(df, hide_index=True, width="stretch")

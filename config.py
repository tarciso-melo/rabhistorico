"""Configurações compartilhadas por todos os scripts.

Normalmente você não precisa mexer aqui.
"""
import os
from pathlib import Path

# Endereço da pasta pública da ANAC com o histórico mensal do RAB
URL_BASE = os.environ.get(
    "RAB_URL_BASE",
    "https://sistemas.anac.gov.br/dadosabertos/Aeronaves/RAB/Historico_RAB/",
)

# Pastas (criadas automaticamente ao lado destes scripts)
PASTA_PROJETO = Path(__file__).resolve().parent
PASTA_DADOS = PASTA_PROJETO / "dados"
PASTA_BRUTOS = PASTA_DADOS / "brutos"            # arquivos originais da ANAC
PASTA_PROCESSADOS = PASTA_DADOS / "processados"  # um Parquet padronizado por mês
MANIFESTO = PASTA_DADOS / "manifesto.json"        # controle do que já foi baixado
BANCO = PASTA_DADOS / "rab.duckdb"                # o banco de dados final

# Ordem de preferência quando o mesmo mês existe em mais de um formato.
# (Os ".xls" da ANAC, na verdade, são arquivos de texto separados por ";".)
PREFERENCIA_FORMATO = ["csv", "json", "xls"]

# Primeiro mês da série
MES_INICIAL = "2017-01"

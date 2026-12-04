# Histórico de proprietários de aeronaves (RAB / ANAC)

Este projeto baixa todos os retratos mensais do RAB publicados pela ANAC desde 2017-01. Depois, junta tudo num banco de dados único (`dados/rab.duckdb`) e mostra, para cada aeronave, **quem foi o dono, de quando até quando**.

## Arquivos

| Arquivo | Para que serve |
|---|---|
| `baixar.py` | Baixa os arquivos da ANAC, só o que for novo ou republicado |
| `processar.py` | Padroniza os dados e monta o banco `dados/rab.duckdb` |
| `consultar.py` | Faz consultas pelo terminal e exporta para Excel |
| `app.py` | Abre uma tela de consulta no navegador |
| `atualizar.bat` | Roda `baixar` + `processar` de uma vez (para agendar) |
| `config.py` | Configurações (normalmente não precisa mexer) |

---

## Passo a passo (Windows)

### 1. Instale o Python (só uma vez)
1. Entre em https://www.python.org/downloads/ e baixe a versão mais recente.
2. Na **primeira tela** do instalador, marque **"Add python.exe to PATH"**. Depois clique em *Install Now*.
3. Para conferir, abra o **Prompt de Comando** (tecla Windows, digite `cmd`, Enter) e digite:
   ```
   py --version
   ```
   Se aparecer `Python 3.x.x`, está tudo certo.

### 2. Coloque o projeto numa pasta
Descompacte o .zip, por exemplo em `C:\rab_historico`. Evite pastas sincronizadas, como OneDrive ou Google Drive, porque o banco fica grande.

### 3. Abra o terminal dentro da pasta
No Explorador de Arquivos, abra a pasta, clique na barra de endereço, digite `cmd` e tecle Enter. Vai abrir um terminal já dentro dela.

### 4. Instale as bibliotecas (só uma vez)
```
py -m pip install -r requirements.txt
```

### 5. Baixe os dados
```
py baixar.py
```
- Na primeira vez são cerca de 120 arquivos (uns 2,5 GB). Pode demorar de 20 minutos a algumas horas, conforme a internet e o servidor da ANAC.
- **Se cair ou você fechar, basta rodar de novo**: ele continua de onde parou.

### 6. Monte o banco
```
py processar.py
```
No final ele mostra quantos meses entraram, quais meses faltam, quantas aeronaves existem e quantas trocas de dono encontrou. Leva alguns minutos na primeira vez; depois, só reprocessa o que mudou.

### 7. Consulte
**Opção A — tela no navegador (mais fácil):**
```
py -m streamlit run app.py
```
O navegador abre sozinho. Para parar, volte ao terminal e aperte `Ctrl + C`.

**Opção B — terminal:**
```
py consultar.py PR-ABC                histórico de uma matrícula
py consultar.py PR-ABC --excel        idem + salva Excel em "relatorios"
py consultar.py --dono "nome ou CNPJ" aeronaves que já foram dessa pessoa/empresa
py consultar.py --mais-trocas         aeronaves que mais trocaram de dono
```

### 8. Atualização automática todo mês
1. Abra o **Agendador de Tarefas** do Windows → *Criar Tarefa Básica*.
2. Nome: "Atualizar RAB" → *Mensalmente* → escolha o dia 5, por exemplo.
3. Ação: *Iniciar um programa* → selecione o arquivo `atualizar.bat` desta pasta.
4. Em *Iniciar em*, cole o caminho da pasta (ex.: `C:\rab_historico`).

O resultado de cada execução fica em `atualizacao.log`.

> No Mac ou Linux, troque `py` por `python3` em todos os comandos.

---

## Como o histórico é montado

1. **Um arquivo por mês.** Quando um mês existe em mais de um formato, a preferência é csv > json > xls. Os ".xls" da ANAC, na verdade, são texto separado por `;`.
2. **Identidade da aeronave = fabricante + número de série.** Por isso, uma aeronave que trocou de matrícula (ex.: PP-AAA → PS-ZZZ) continua com um histórico só.
3. **Troca de dono.** Os nomes dos proprietários são padronizados: sem acento, maiúsculas, `S/A` = `SA`, `LTDA.` = `LTDA`. Só conta como troca quando o *conjunto* de proprietários muda. Isso evita falsas trocas por diferença de grafia ou pela mudança de formato da ANAC em 2026.
4. **Meses faltando** (ex.: 2019-05, 2019-12) aparecem como `transferência entre AAAA-MM e AAAA-MM`. Não dá para saber o mês exato.
5. **Meses duplicados** (conteúdo idêntico ao de outro mês, ex.: 2021-06 = 2021-05) são ignorados no cálculo do histórico.
6. Meses em que os proprietários vêm como "Indisponível" são pulados, sem gerar troca falsa.

## Tabelas do banco (`dados/rab.duckdb`)

| Tabela | Conteúdo |
|---|---|
| `historico` | **Principal.** Um período de posse por linha: proprietários, documento, UF, desde, até, quando mudou, data/preço de venda (quando a ANAC informa) |
| `aeronaves` | Resumo de cada aeronave: matrícula atual, todas as matrículas, modelo, quantidade de donos |
| `aeronaves_mes` | Retrato completo: uma linha por aeronave por mês |
| `proprietarios_mes` | Uma linha por proprietário por aeronave por mês (bom para buscar por CNPJ) |
| `meses` | Controle: meses publicados, faltantes e duplicados |

### Quer usar SQL direto?
Instale o DBeaver Community (gratuito, https://dbeaver.io) → *Nova conexão* → **DuckDB** → aponte para `dados\rab.duckdb`. Feche a tela do Streamlit antes de rodar o `processar.py`, senão o banco fica travado. Exemplos:

```sql
-- histórico de uma matrícula
SELECT h.* FROM historico h
WHERE aeronave_id IN (SELECT aeronave_id FROM aeronaves_mes WHERE marca = 'PRABC')
ORDER BY aeronave_id, sequencia;

-- quantas transferências por ano
SELECT left(primeiro_mes, 4) AS ano, count(*) FROM historico
WHERE sequencia > 1 GROUP BY 1 ORDER BY 1;

-- empresas com mais aeronaves hoje
SELECT proprietarios, count(*) FROM historico WHERE dono_atual
GROUP BY 1 ORDER BY 2 DESC LIMIT 50;
```

## Limitações (importante saber)
- O histórico começa em 2017-01. Quem era dono antes disso aparece só como "já era o dono no início da base".
- Os dados são mensais. Se a aeronave mudou de dono duas vezes no mesmo mês, só a última troca aparece.
- Se a ANAC mudar o nome do fabricante de uma aeronave, ela pode aparecer como duas aeronaves diferentes. O `consultar.py` avisa quando encontra o mesmo número de série com outro fabricante.
- A ANAC mascara o CPF de pessoas físicas (ex.: `169XXXXXX87`). A base tem dados pessoais: siga a LGPD se for compartilhar ou usar comercialmente.

## Problemas comuns
| Mensagem | Solução |
|---|---|
| `'py' não é reconhecido...` | Reinstale o Python marcando "Add python.exe to PATH" |
| `ERRO de certificado SSL` | `py -m pip install pip-system-certs` e rode de novo |
| `feche o app de consulta...` | Pare o Streamlit (Ctrl+C) ou feche o DBeaver e rode o `processar.py` de novo |
| Um mês com `ERRO` no processamento | A ANAC pode ter mudado o formato de novo. Os outros meses continuam funcionando; anote o mês e a mensagem |

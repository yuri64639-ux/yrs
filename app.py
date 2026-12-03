import os
import socket
import sqlite3
import datetime
from flask import Flask, request, jsonify, render_template_string

app = Flask(__name__)
DB_PATH = "espetaria_mesas.db"

# ==============================================================================
# CONFIGURAÇÕES DAS IMPRESSORAS E MODO DE TESTE
# ==============================================================================
# Deixe True para testar no terminal sem precisar das impressoras físicas ligadas.
# Mude para False quando for imprimir nas impressoras térmicas reais na rede.
MODO_SIMULACAO = True

# Senha da Area do Gerente (aba de Vendas do Dia, Cadastro de Produtos e Cancelamentos).
# TROQUE por uma senha sua antes de usar no movimento real.
SENHA_GERENTE = "1234"

# Garcons autorizados a lancar pedidos: agora ficam cadastrados no banco (tabela
# garcons) pela area do gerente. A lista abaixo e so uma carga inicial, usada uma
# unica vez, quando a tabela estiver vazia. Pode deixar vazia.
GARCONS_INICIAIS = {
    # "Joao": "1234",
    # "Pedro": "4321",
}

TOKENS_GARCON = {}

GERENTE_TOKEN = os.urandom(16).hex()

IMPRESSORAS = {
    "churrasqueira": {"ip": "192.168.1.201", "porta": 9100, "titulo": "CHURRASQUEIRA"},
    "copa": {"ip": "192.168.1.202", "porta": 9100, "titulo": "COPA / BEBIDAS"},
    "caixa": {"ip": "192.168.1.202", "porta": 9100, "titulo": "CAIXA / FECHAMENTO"}
}

# Cardápio inicial (usado apenas na primeira vez para popular o banco de dados)
CARDAPIO_INICIAL = [
    {"nome": "Espeto Carne", "preco": 12.00, "setor": "churrasqueira", "estoque": 50},
    {"nome": "Espeto Frango", "preco": 10.00, "setor": "churrasqueira", "estoque": 50},
    {"nome": "Espeto Medalhao", "preco": 14.00, "setor": "churrasqueira", "estoque": 40},
    {"nome": "Espeto Kafta", "preco": 12.00, "setor": "churrasqueira", "estoque": 40},
    {"nome": "Espeto Coracao", "preco": 12.00, "setor": "churrasqueira", "estoque": 40},
    {"nome": "Queijo Coalho", "preco": 11.00, "setor": "churrasqueira", "estoque": 30},
    {"nome": "Pao de Alho", "preco": 9.00, "setor": "churrasqueira", "estoque": 30},
    {"nome": "Jantinha Completa", "preco": 22.00, "setor": "churrasqueira", "estoque": 25},
    {"nome": "Refrigerante Lata", "preco": 6.00, "setor": "copa", "estoque": 60},
    {"nome": "Cerveja Long Neck", "preco": 9.00, "setor": "copa", "estoque": 60},
    {"nome": "Cerveja 600ml", "preco": 15.00, "setor": "copa", "estoque": 48},
    {"nome": "Agua Mineral", "preco": 4.00, "setor": "copa", "estoque": 40}
]

# ==============================================================================
# BANCO DE DADOS LOCAL (SQLITE)
# ==============================================================================
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        # Tabela de Produtos e Estoque
        conn.execute("""
            CREATE TABLE IF NOT EXISTS produtos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                preco REAL NOT NULL,
                setor TEXT NOT NULL,
                estoque INTEGER NOT NULL DEFAULT 0
            )
        """)

        # Popula com o cardápio inicial se a tabela estiver vazia
        qtd_produtos = conn.execute("SELECT COUNT(*) as total FROM produtos").fetchone()["total"]
        if qtd_produtos == 0:
            for item in CARDAPIO_INICIAL:
                conn.execute(
                    "INSERT INTO produtos (nome, preco, setor, estoque) VALUES (?, ?, ?, ?)",
                    (item["nome"], item["preco"], item["setor"], item["estoque"])
                )

        # Tabela de Itens dos Pedidos
        conn.execute("""
            CREATE TABLE IF NOT EXISTS pedidos_itens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                produto_id INTEGER,
                mesa TEXT NOT NULL,
                garcom TEXT,
                produto_nome TEXT NOT NULL,
                preco REAL NOT NULL,
                qtd INTEGER NOT NULL,
                setor TEXT NOT NULL,
                obs TEXT,
                data_dia TEXT NOT NULL,
                hora TEXT NOT NULL,
                status TEXT DEFAULT 'ABERTO',
                forma_pagamento TEXT
            )
        """)

        # Tabela de Garcons (login da area de lancamentos)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS garcons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                senha TEXT NOT NULL,
                ativo INTEGER NOT NULL DEFAULT 1
            )
        """)

        # Carga inicial dos garcons, apenas na primeira vez
        qtd_garcons = conn.execute("SELECT COUNT(*) AS total FROM garcons").fetchone()["total"]
        if qtd_garcons == 0:
            for nome, senha in GARCONS_INICIAIS.items():
                conn.execute("INSERT INTO garcons (nome, senha) VALUES (?, ?)", (nome, senha))

        # Garante compatibilidade caso o banco já exista sem as colunas mais novas
        colunas = [row["name"] for row in conn.execute("PRAGMA table_info(pedidos_itens)").fetchall()]
        if "data_dia" not in colunas:
            hoje = datetime.datetime.now().strftime("%Y-%m-%d")
            conn.execute(f"ALTER TABLE pedidos_itens ADD COLUMN data_dia TEXT DEFAULT '{hoje}'")
        if "forma_pagamento" not in colunas:
            conn.execute("ALTER TABLE pedidos_itens ADD COLUMN forma_pagamento TEXT")
        if "produto_id" not in colunas:
            conn.execute("ALTER TABLE pedidos_itens ADD COLUMN produto_id INTEGER")

        conn.commit()

init_db()

# ==============================================================================
# FUNÇÕES DE IMPRESSÃO TÉRMICA (ESC/POS)
# ==============================================================================
def remover_acentos(texto):
    if not texto:
        return ""
    mapa = str.maketrans(
        "áàãâéèêíìîóòõôúùûçÁÀÃÂÉÈÊÍÌÎÓÒÕÔÚÙÛÇ",
        "aaaaeeeiiioooouuucAAAAEEEIIIOOOOUUUC"
    )
    return texto.translate(mapa)

def formatar_moeda_cupom(valor):
    return f"R$ {valor:8.2f}".replace(".", ",")

def montar_cupom_escpos(mesa, garcom, setor_info, itens, cancelamento=False):
    agora = datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    titulo = remover_acentos(setor_info["titulo"])
    mesa_limpa = remover_acentos(mesa)
    garcom_limpo = remover_acentos(garcom or "Balcao")

    ESC = b"\x1b"
    GS = b"\x1d"
    INIT = ESC + b"@"
    CENTRO = ESC + b"a\x01"
    ESQUERDA = ESC + b"a\x00"
    NEGRITO_ON = ESC + b"E\x01"
    NEGRITO_OFF = ESC + b"E\x00"
    FONTE_DUPLA = GS + b"!\x11"
    FONTE_NORMAL = GS + b"!\x00"
    CORTAR = GS + b"V\x42\x00"

    linhas = []
    linhas.append(INIT)
    linhas.append(CENTRO + FONTE_DUPLA + NEGRITO_ON)
    if cancelamento:
        linhas.append(b"!!! CANCELAMENTO !!!\n")
    linhas.append(f"*** {titulo} ***\n".encode("cp850", errors="replace"))
    linhas.append(FONTE_NORMAL + NEGRITO_OFF)
    linhas.append(b"------------------------------------------\n")
    linhas.append(ESQUERDA + FONTE_DUPLA + NEGRITO_ON)
    linhas.append(f"MESA: {mesa_limpa}\n".encode("cp850", errors="replace"))
    linhas.append(FONTE_NORMAL + NEGRITO_OFF)
    linhas.append(f"Garcom: {garcom_limpo} | {agora}\n".encode("cp850", errors="replace"))
    linhas.append(b"==========================================\n")

    for item in itens:
        nome = remover_acentos(item["nome"])
        qtd = item["qtd"]
        obs = remover_acentos(item.get("obs", ""))
        prefixo = "CANCELAR: " if cancelamento else ""
        linhas.append(NEGRITO_ON + FONTE_DUPLA)
        linhas.append(f"{prefixo}{qtd}x {nome}\n".encode("cp850", errors="replace"))
        linhas.append(FONTE_NORMAL + NEGRITO_OFF)
        if obs:
            linhas.append(f"   >> OBS: {obs}\n".encode("cp850", errors="replace"))
        linhas.append(b"------------------------------------------\n")

    linhas.append(b"\n\n\n")
    linhas.append(CORTAR)
    return b"".join(linhas)

def montar_cupom_fechamento(dados_relatorio):
    agora = datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    data_br = datetime.datetime.strptime(dados_relatorio["data"], "%Y-%m-%d").strftime("%d/%m/%Y")

    ESC = b"\x1b"
    GS = b"\x1d"
    INIT = ESC + b"@"
    CENTRO = ESC + b"a\x01"
    ESQUERDA = ESC + b"a\x00"
    NEGRITO_ON = ESC + b"E\x01"
    NEGRITO_OFF = ESC + b"E\x00"
    FONTE_DUPLA = GS + b"!\x11"
    FONTE_NORMAL = GS + b"!\x00"
    CORTAR = GS + b"V\x42\x00"

    linhas = []
    linhas.append(INIT)
    linhas.append(CENTRO + FONTE_DUPLA + NEGRITO_ON)
    linhas.append(b"FECHAMENTO DE CAIXA\n")
    linhas.append(FONTE_NORMAL + NEGRITO_OFF)
    linhas.append(f"Data Movimento: {data_br}\n".encode("cp850", errors="replace"))
    linhas.append(f"Impresso em: {agora}\n".encode("cp850", errors="replace"))
    linhas.append(b"==========================================\n")

    linhas.append(ESQUERDA + NEGRITO_ON)
    linhas.append(b"RESUMO FINANCEIRO\n")
    linhas.append(NEGRITO_OFF)
    linhas.append(f"Total Faturado:    {formatar_moeda_cupom(dados_relatorio['total_faturado'])}\n".encode("cp850"))
    linhas.append(f"Em Aberto Mesas:   {formatar_moeda_cupom(dados_relatorio['total_aberto'])}\n".encode("cp850"))
    linhas.append(f"Qtd Itens Vend.:   {dados_relatorio['total_itens']} un.\n".encode("cp850"))
    linhas.append(b"------------------------------------------\n")

    linhas.append(NEGRITO_ON + b"POR FORMA DE PAGAMENTO\n" + NEGRITO_OFF)
    if dados_relatorio["por_pagamento"]:
        for pg in dados_relatorio["por_pagamento"]:
            forma = remover_acentos(pg["forma"]).ljust(18)
            val = formatar_moeda_cupom(pg["valor"])
            linhas.append(f"{forma} {val}\n".encode("cp850", errors="replace"))
    else:
        linhas.append(b"Nenhuma conta fechada nesta data.\n")
    linhas.append(b"------------------------------------------\n")

    linhas.append(NEGRITO_ON + b"FATURAMENTO POR SETOR\n" + NEGRITO_OFF)
    for st in dados_relatorio["por_setor"]:
        nome_st = "Churrasqueira" if st["setor"] == "churrasqueira" else "Copa / Bebidas"
        val = formatar_moeda_cupom(st["valor"])
        linhas.append(f"{nome_st.ljust(18)} {val}\n".encode("cp850", errors="replace"))
    linhas.append(b"------------------------------------------\n")

    linhas.append(NEGRITO_ON + b"ITENS MAIS VENDIDOS\n" + NEGRITO_OFF)
    if dados_relatorio["ranking"]:
        for idx, item in enumerate(dados_relatorio["ranking"], start=1):
            nome = remover_acentos(item["nome"])[:22].ljust(22)
            qtd = f"{item['qtd']}x".rjust(4)
            val = f"R${item['valor']:.2f}".replace(".", ",").rjust(10)
            linhas.append(f"{qtd} {nome} {val}\n".encode("cp850", errors="replace"))
    else:
        linhas.append(b"Sem itens vendidos.\n")

    linhas.append(b"==========================================\n")
    linhas.append(CENTRO + NEGRITO_ON + FONTE_DUPLA)
    linhas.append(f"TOTAL: R$ {dados_relatorio['total_faturado']:.2f}\n".replace(".", ",").encode("cp850"))
    linhas.append(FONTE_NORMAL + NEGRITO_OFF)
    linhas.append(b"\n\n\n")
    linhas.append(CORTAR)
    return b"".join(linhas)


def despachar_socket(config, dados_escpos):
    if MODO_SIMULACAO:
        print("\n" + "=" * 50)
        print(f"[SIMULACAO DE IMPRESSAO] Destino: {config['ip']}:{config['porta']} ({config['titulo']})")
        print("-" * 50)
        print(dados_escpos.decode("cp850", errors="ignore"))
        print("=" * 50 + "\n")
        return True, "Simulado com sucesso no terminal"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(3.0)
            s.connect((config["ip"], config["porta"]))
            s.sendall(dados_escpos)
        return True, f"Impresso em {config['ip']}"
    except Exception as e:
        return False, f"Falha na impressora {config['titulo']} ({config['ip']}): {str(e)}"


def enviar_para_impressora(setor, mesa, garcom, itens, cancelamento=False):
    config = IMPRESSORAS[setor]
    dados_escpos = montar_cupom_escpos(mesa, garcom, config, itens, cancelamento=cancelamento)
    return despachar_socket(config, dados_escpos)


# ==============================================================================
# CONSULTA DO RELATÓRIO DIÁRIO
# ==============================================================================
def gerar_dados_relatorio(data_str):
    with get_db() as conn:
        fechados = conn.execute("""
            SELECT produto_nome, setor, SUM(qtd) AS total_qtd, SUM(preco * qtd) AS total_valor
            FROM pedidos_itens
            WHERE data_dia = ? AND status = 'FECHADO'
            GROUP BY produto_nome, setor
            ORDER BY total_qtd DESC, total_valor DESC
        """, (data_str,)).fetchall()
        pagamentos = conn.execute("""
            SELECT COALESCE(forma_pagamento, 'Nao informado') AS forma, SUM(preco * qtd) AS total_valor
            FROM pedidos_itens
            WHERE data_dia = ? AND status = 'FECHADO'
            GROUP BY forma
            ORDER BY total_valor DESC
        """, (data_str,)).fetchall()
        setores = conn.execute("""
            SELECT setor, SUM(preco * qtd) AS total_valor
            FROM pedidos_itens
            WHERE data_dia = ? AND status = 'FECHADO'
            GROUP BY setor
        """, (data_str,)).fetchall()
        abertos = conn.execute("""
            SELECT COALESCE(SUM(preco * qtd), 0) AS total_aberto
            FROM pedidos_itens
            WHERE data_dia = ? AND status = 'ABERTO'
        """, (data_str,)).fetchone()

    ranking = [
        {"nome": r["produto_nome"], "setor": r["setor"],
         "qtd": int(r["total_qtd"]), "valor": float(r["total_valor"])}
        for r in fechados
    ]
    total_faturado = sum(item["valor"] for item in ranking)
    total_itens = sum(item["qtd"] for item in ranking)
    total_aberto = float(abertos["total_aberto"] or 0.0)
    por_pagamento = [{"forma": p["forma"], "valor": float(p["total_valor"])} for p in pagamentos]

    mapa_setor = {"churrasqueira": 0.0, "copa": 0.0}
    for s in setores:
        mapa_setor[s["setor"]] = float(s["total_valor"])
    por_setor = [
        {"setor": "churrasqueira", "valor": mapa_setor["churrasqueira"]},
        {"setor": "copa", "valor": mapa_setor["copa"]},
    ]
    return {
        "data": data_str,
        "total_faturado": total_faturado,
        "total_aberto": total_aberto,
        "total_itens": total_itens,
        "ranking": ranking,
        "por_pagamento": por_pagamento,
        "por_setor": por_setor,
    }


# ==============================================================================
# CADASTRO DE PRODUTOS (validação)
# ==============================================================================
SETORES_VALIDOS = ["churrasqueira", "copa"]


def validar_produto(dados):
    nome = (dados.get("nome") or "").strip()
    setor = (dados.get("setor") or "").strip()
    try:
        preco = round(float(str(dados.get("preco", "")).replace(",", ".")), 2)
        estoque = int(dados.get("estoque", 0) or 0)
    except (TypeError, ValueError):
        return None, "Preço ou estoque inválido"
    if not nome:
        return None, "Informe o nome do produto"
    if preco <= 0:
        return None, "O preço deve ser maior que zero"
    if estoque < 0:
        return None, "O estoque não pode ser negativo"
    if setor not in SETORES_VALIDOS:
        return None, "Setor inválido"
    return {"nome": nome, "preco": preco, "setor": setor, "estoque": estoque}, None


# ==============================================================================
# INTERFACE WEB (HTML + CSS + JS)
# ==============================================================================
HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PDV Espetaria - Sistema Completo</title>
<style>
* { box-sizing: border-box; font-family: 'Segoe UI', Tahoma, sans-serif; }
body { margin: 0; padding: 15px; background: #f4f4f9; color: #333; }
h1 { text-align: center; color: #b71c1c; margin: 0 0 12px 0; font-size: 1.4rem; }
.badge-modo { display: block; text-align: center; background: #fff3cd; color: #856404; padding: 6px; border-radius: 6px; margin: 0 auto 15px auto; max-width: 1100px; font-size: 0.85rem; border: 1px solid #ffeeba; }
.tabs { display: flex; gap: 8px; max-width: 1100px; margin: 0 auto 15px auto; flex-wrap: wrap; }
.tab-btn { flex: 1; min-width: 110px; padding: 12px 8px; border: none; border-radius: 8px; font-size: 0.92rem; font-weight: bold; cursor: pointer; background: #e0e0e0; color: #444; }
.tab-btn.active { background: #b71c1c; color: #fff; box-shadow: 0 2px 6px rgba(183,28,28,0.3); }
.badge-count { background: #fff; color: #b71c1c; padding: 2px 7px; border-radius: 12px; font-size: 0.8rem; margin-left: 4px; }
.tela { display: none; }
.tela.active { display: block; }
.container { display: flex; flex-wrap: wrap; gap: 20px; max-width: 1100px; margin: auto; }
.card { background: #fff; padding: 18px; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,0.1); flex: 1; min-width: 310px; }
h2 { margin-top: 0; border-bottom: 2px solid #eee; padding-bottom: 8px; font-size: 1.15rem; }
.row-inputs { display: flex; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }
.form-group { flex: 1; min-width: 130px; margin-bottom: 12px; }
label { display: block; font-weight: bold; margin-bottom: 4px; font-size: 0.85rem; }
input, select { width: 100%; padding: 10px; border: 1px solid #ccc; border-radius: 6px; font-size: 1rem; }
.grid-produtos { display: grid; grid-template-columns: repeat(auto-fill, minmax(138px, 1fr)); gap: 10px; }
.btn-produto { border-radius: 6px; padding: 10px 8px; cursor: pointer; text-align: center; border: 1px solid #ccc; display: flex; flex-direction: column; justify-content: center; }
.btn-produto.churrasqueira { background: #fff3e0; border-color: #ffb74d; }
.btn-produto.churrasqueira strong { color: #e65100; }
.btn-produto.copa { background: #e3f2fd; border-color: #64b5f6; }
.btn-produto.copa strong { color: #1565c0; }
.btn-produto:active:not(:disabled) { transform: scale(0.96); }
.btn-produto:disabled { opacity: 0.45; cursor: not-allowed; filter: grayscale(70%); }
.btn-produto strong { display: block; font-size: 0.95rem; }
.btn-produto span { font-size: 0.85rem; color: #333; margin-top: 2px; }
.btn-produto small { font-size: 0.74rem; color: #555; margin-top: 3px; font-weight: bold; }
.btn-produto small.baixo { color: #d84315; }
.setor-box { margin-top: 15px; border: 1px dashed #999; border-radius: 6px; padding: 10px; }
.setor-titulo { font-weight: bold; font-size: 0.95rem; margin-bottom: 8px; padding: 5px 8px; border-radius: 4px; }
.titulo-churras { background: #ffe0b2; color: #bf360c; }
.titulo-copa { background: #bbdefb; color: #0d47a1; }
table { width: 100%; border-collapse: collapse; }
td, th { padding: 8px 6px; border-bottom: 1px solid #eee; font-size: 0.9rem; text-align: left; }
.btn-remover { background: #e53935; color: white; border: none; padding: 4px 8px; border-radius: 4px; cursor: pointer; }
.total-box { font-size: 1.35rem; font-weight: bold; text-align: right; margin-top: 15px; color: #2e7d32; }
.acoes { display: flex; gap: 10px; margin-top: 15px; }
.btn-finalizar { flex: 1; background: #2e7d32; color: white; border: none; padding: 14px; font-size: 1rem; border-radius: 6px; cursor: pointer; font-weight: bold; }
.btn-finalizar:disabled { background: #a5d6a7; cursor: wait; }
.btn-limpar { background: #757575; color: white; border: none; padding: 14px; font-size: 1rem; border-radius: 6px; cursor: pointer; }
.status-msg { margin-top: 12px; padding: 10px; border-radius: 6px; display: none; font-size: 0.9rem; max-width: 1100px; }
.status-ok { background: #d4edda; color: #155724; border: 1px solid #c3e6cb; }
.status-erro { background: #f8d7da; color: #721c24; border: 1px solid #f5c6cb; }
.grid-mesas { display: grid; grid-template-columns: repeat(auto-fill, minmax(310px, 1fr)); gap: 16px; width: 100%; }
.mesa-card { background: #fff; border-radius: 8px; padding: 16px; box-shadow: 0 2px 8px rgba(0,0,0,0.1); border-top: 5px solid #e65100; display: flex; flex-direction: column; justify-content: space-between; }
.mesa-header { display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #eee; padding-bottom: 8px; margin-bottom: 10px; }
.mesa-nome { font-size: 1.2rem; font-weight: bold; color: #222; }
.mesa-hora { font-size: 0.8rem; color: #777; }
.mesa-itens { max-height: 240px; overflow-y: auto; margin-bottom: 10px; }
.mesa-item-row { display: flex; justify-content: space-between; align-items: center; padding: 6px 0; border-bottom: 1px dashed #eee; font-size: 0.88rem; gap: 6px; }
.mesa-item-info { flex: 1; }
.btn-excluir-item { background: #ffebee; color: #c62828; border: 1px solid #ef9a9a; border-radius: 4px; padding: 4px 7px; font-size: 0.78rem; cursor: pointer; font-weight: bold; }
.mesa-total { font-size: 1.25rem; font-weight: bold; color: #2e7d32; text-align: right; margin: 8px 0; }
.mesa-acoes { display: flex; gap: 8px; margin-top: 8px; }
.btn-add-mesa { flex: 1; background: #1565c0; color: #fff; border: none; padding: 10px; border-radius: 6px; font-weight: bold; cursor: pointer; }
.btn-fechar-mesa { flex: 1; background: #2e7d32; color: #fff; border: none; padding: 10px; border-radius: 6px; font-weight: bold; cursor: pointer; }
.badge-estoque { display: inline-block; padding: 3px 8px; border-radius: 12px; font-weight: bold; font-size: 0.82rem; }
.est-ok { background: #e8f5e9; color: #2e7d32; }
.est-baixo { background: #fff3e0; color: #ef6c00; }
.est-zero { background: #ffebee; color: #c62828; }
.btn-est { border: 1px solid #ccc; background: #f5f5f5; padding: 5px 9px; border-radius: 4px; cursor: pointer; font-weight: bold; font-size: 0.82rem; margin: 1px; }
.btn-est-add { background: #e3f2fd; border-color: #90caf9; color: #1565c0; }
.btn-est-del { background: #ffebee; border-color: #ef9a9a; color: #c62828; }
.kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 15px; width: 100%; margin-bottom: 20px; }
.kpi-card { background: #fff; padding: 16px; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,0.08); border-left: 5px solid #2e7d32; }
.kpi-card.aberto { border-left-color: #f57c00; }
.kpi-card.itens { border-left-color: #1565c0; }
.kpi-label { font-size: 0.85rem; color: #666; font-weight: bold; }
.kpi-val { font-size: 1.5rem; font-weight: bold; color: #222; margin-top: 5px; }
.barra-bg { width: 100%; background: #eee; height: 8px; border-radius: 4px; margin-top: 4px; overflow: hidden; }
.barra-fill-churras { height: 100%; background: #ef6c00; }
.barra-fill-copa { height: 100%; background: #1976d2; }
.btn-imprimir-caixa { background: #212121; color: #fff; border: none; padding: 12px 18px; border-radius: 6px; font-size: 0.95rem; font-weight: bold; cursor: pointer; }
.sub-abas { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 15px; }
.sub-aba {
  padding: 9px 14px; border: 1px solid #ccc; border-radius: 20px; background: #fff;
  color: #444; font-size: 0.9rem; font-weight: bold; cursor: pointer;
}
.sub-aba.active { background: #b71c1c; border-color: #b71c1c; color: #fff; }
.sub-painel { display: none; }
.sub-painel.active { display: flex; }
.modal-bg { position: fixed; inset: 0; background: rgba(0,0,0,0.55); display: none; align-items: center; justify-content: center; padding: 15px; z-index: 999; }
.modal-box { background: #fff; padding: 20px; border-radius: 10px; max-width: 380px; width: 100%; box-shadow: 0 4px 16px rgba(0,0,0,0.25); }
.modal-box h3 { margin-top: 0; color: #222; }
</style>
</head>
<body>
<h1>🔥 PDV Espetaria - Gestão Completa</h1>
{% if modo_simulacao %}
<div class="badge-modo">⚠️ MODO SIMULACAO ATIVO: Os cupons (setores e fechamento) aparecem no terminal do Python.</div>
{% endif %}

<div class="tabs">
  <button class="tab-btn active" data-tela="pedido" onclick="abrirAba('pedido')">➕ Lançar Pedido</button>
  <button class="tab-btn" data-tela="mesas" onclick="abrirAba('mesas')">🪑 Mesas Abertas <span class="badge-count" id="qtdMesas">0</span></button>
  <button class="tab-btn" data-tela="gerente" onclick="entrarGerente()">🔒 Área do Gerente</button>
</div>

<div id="status" class="status-msg" style="margin: 0 auto 15px auto;"></div>

<!-- ============ LANÇAR PEDIDO ============ -->
<div class="tela active" id="tela-pedido">
  <div class="container" id="portaoGarcom">
    <div class="card" style="max-width: 420px; margin: auto;">
      <h2>👨‍🍳 Área do Garçom</h2>
      <p style="font-size: 0.9rem; color: #666;">Entre com seu nome e sua senha para lançar pedidos.</p>
      <div class="form-group"><label>Nome do garçom</label>
        <input id="garcomNome" list="listaGarcons" placeholder="Seu nome" onkeydown="if(event.key==='Enter') entrarGarcom()">
        <datalist id="listaGarcons"></datalist>
      </div>
      <div class="form-group"><label>Senha</label>
        <input type="password" id="garcomSenha" inputmode="numeric" onkeydown="if(event.key==='Enter') entrarGarcom()">
      </div>
      <div id="erroGarcom" class="status-msg status-erro"></div>
      <div class="acoes"><button class="btn-finalizar" onclick="entrarGarcom()">🔓 Entrar</button></div>
    </div>
  </div>

  <div class="container" id="painelGarcom" style="display: none;">
    <div class="card" style="flex: 2;">
      <div class="row-inputs">
        <div class="form-group"><label>Garçom</label><input id="garcom" disabled></div>
        <div class="form-group" style="flex: 0 0 auto;"><label>&nbsp;</label>
          <button class="btn-limpar" onclick="sairGarcom()">🔒 Trocar garçom</button>
        </div>
      </div>
      <div class="row-inputs">
        <div class="form-group"><label>1. Mesa / Cliente *</label><input id="mesa" placeholder="Ex.: 5"></div>
      </div>
      <div class="form-group"><label>2. Observacao do proximo item</label><input id="obs" placeholder="Ex.: bem passado, sem cebola"></div>
      <label>3. Toque no Produto</label>
      <div class="setor-box">
        <div class="setor-titulo titulo-churras">🔥 CHURRASQUEIRA ({{ ip_churras }})</div>
        <div class="grid-produtos" id="grid-churrasqueira"></div>
      </div>
      <div class="setor-box">
        <div class="setor-titulo titulo-copa">🧊 COPA / BEBIDAS ({{ ip_copa }})</div>
        <div class="grid-produtos" id="grid-copa"></div>
      </div>
    </div>
    <div class="card">
      <h2>Comanda: <span id="comandaMesa">---</span></h2>
      <table><tbody id="comanda"></tbody></table>
      <div class="total-box" id="totalComanda">Total: R$ 0,00</div>
      <div class="acoes">
        <button class="btn-finalizar" id="btnEnviar" onclick="enviarPedido()">🖨️ Enviar e Salvar na Mesa</button>
        <button class="btn-limpar" onclick="limparComanda()">Limpar</button>
      </div>
    </div>
  </div>
</div>

<!-- ============ MESAS ABERTAS ============ -->
<div class="tela" id="tela-mesas">
  <div class="container"><div class="grid-mesas" id="gridMesas"></div></div>
</div>

<!-- ============ ÁREA DO GERENTE (SENHA) ============ -->
<div class="tela" id="tela-gerente">
  <div class="container">

    <div class="card" id="portaoGerente" style="max-width: 420px; margin: auto;">
      <h2>🔒 Área do Gerente</h2>
      <p style="font-size: 0.9rem; color: #666;">Digite a senha para ver as vendas do dia, cadastrar produtos e consultar os cancelamentos.</p>
      <div class="form-group"><label>Senha</label>
        <input type="password" id="senhaGerente" inputmode="numeric" onkeydown="if(event.key==='Enter') liberarGerente()">
      </div>
      <div id="erroSenha" class="status-msg status-erro"></div>
      <div class="acoes"><button class="btn-finalizar" onclick="liberarGerente()">🔓 Entrar</button></div>
    </div>

    <div id="painelGerente" style="display: none; width: 100%; flex-wrap: wrap;">

      <div class="sub-abas">
        <button class="sub-aba active" data-sub="ger-vendas" onclick="abrirSubAba('ger-vendas')">📊 Vendas do Dia</button>
        <button class="sub-aba" data-sub="ger-cancelamentos" onclick="abrirSubAba('ger-cancelamentos')">🚫 Cancelamentos</button>
        <button class="sub-aba" data-sub="ger-estoque" onclick="abrirSubAba('ger-estoque')">📦 Estoque</button>
        <button class="sub-aba" data-sub="ger-garcons" onclick="abrirSubAba('ger-garcons')">👨‍🍳 Garçons</button>
        <button class="btn-limpar" style="margin-left: auto;" onclick="sairGerente()">🔒 Sair</button>
      </div>

      <div class="sub-painel active" id="sub-ger-vendas" style="flex-wrap: wrap; gap: 20px;">

      <div class="card" style="flex-basis: 100%;">
        <h2>📊 Vendas do Dia</h2>
        <div class="row-inputs" style="align-items: flex-end;">
          <div class="form-group" style="max-width: 200px;"><label>Data</label><input type="date" id="dataRel" onchange="carregarRelatorio()"></div>
          <div class="form-group"><button class="btn-imprimir-caixa" onclick="imprimirFechamento()">🖨️ Imprimir Fechamento de Caixa</button></div>
          <div class="form-group"><button class="btn-limpar" onclick="sairGerente()">🔒 Sair</button></div>
        </div>
        <div class="kpi-grid" style="margin-bottom: 0;">
          <div class="kpi-card"><div class="kpi-label">Total Faturado</div><div class="kpi-val" id="kpiFat">R$ 0,00</div></div>
          <div class="kpi-card aberto"><div class="kpi-label">Em Aberto nas Mesas</div><div class="kpi-val" id="kpiAberto">R$ 0,00</div></div>
          <div class="kpi-card itens"><div class="kpi-label">Itens Vendidos</div><div class="kpi-val" id="kpiItens">0</div></div>
        </div>
      </div>

      <div class="card" style="min-width: 300px;">
        <h2>Por Setor</h2><div id="relSetor"></div>
        <h2 style="margin-top: 20px;">Por Forma de Pagamento</h2>
        <table><tbody id="relPagamento"></tbody></table>
      </div>
      <div class="card" style="flex: 2;">
        <h2>Itens Mais Vendidos</h2>
        <table><thead><tr><th>#</th><th>Produto</th><th>Qtd</th><th>Valor</th></tr></thead><tbody id="relRanking"></tbody></table>
      </div>

      </div><!-- /sub-ger-vendas -->

      <div class="sub-painel" id="sub-ger-cancelamentos" style="flex-wrap: wrap; gap: 20px;">

      <div class="card" style="flex-basis: 100%;">
        <h2>🛑 Cancelar Itens das Mesas</h2>
        <p style="font-size: 0.9rem; color: #666;">Escolha a mesa, marque os itens e cancele. O estoque é devolvido e um cupom de cancelamento é impresso no setor.</p>
        <div class="form-group" style="max-width: 340px;"><label>Mesa</label>
          <select id="mesaCancelar" onchange="renderItensCancelar()"><option value="">-- escolha a mesa --</option></select>
        </div>
        <div id="itensCancelar"></div>
        <div id="msgCancelar" class="status-msg"></div>
      </div>

      <div class="card" style="flex-basis: 100%;">
        <h2>🚫 Cancelamentos</h2>
        <p id="totalCancelado" style="font-weight: bold; color: #c62828;"></p>
        <div style="overflow-x: auto;">
          <table>
            <thead><tr><th>Hora</th><th>Mesa</th><th>Produto</th><th>Qtd</th><th>Valor</th><th>Garçom</th><th>Motivo</th></tr></thead>
            <tbody id="tabelaCancelamentos"></tbody>
          </table>
        </div>
      </div>

      </div><!-- /sub-ger-cancelamentos -->

      <div class="sub-painel" id="sub-ger-estoque" style="flex-wrap: wrap; gap: 20px;">

      <div class="card" style="flex-basis: 100%;">
        <h2 id="tituloForm">➕ Cadastrar Produto</h2>
        <input type="hidden" id="prodId">
        <div class="row-inputs">
          <div class="form-group" style="flex: 2;"><label>Nome *</label><input id="prodNome" placeholder="Ex.: Espeto Linguiça"></div>
          <div class="form-group"><label>Preço (R$) *</label><input id="prodPreco" inputmode="decimal" placeholder="12,00"></div>
          <div class="form-group"><label>Setor *</label>
            <select id="prodSetor">
              <option value="churrasqueira">Churrasqueira</option>
              <option value="copa">Copa / Bebidas</option>
            </select>
          </div>
          <div class="form-group"><label>Estoque</label><input id="prodEstoque" type="number" min="0" value="0"></div>
        </div>
        <div class="acoes" style="margin-top: 0;">
          <button class="btn-finalizar" onclick="salvarProduto()">💾 Salvar Produto</button>
          <button class="btn-limpar" id="btnCancelarEdicao" style="display: none;" onclick="limparFormProduto()">Cancelar edição</button>
        </div>
      </div>

      </div><!-- /sub-ger-estoque -->

      <div class="sub-painel" id="sub-ger-garcons" style="flex-wrap: wrap; gap: 20px;">

      <div class="card" style="flex-basis: 100%;">
        <h2>👨‍🍳 Cadastro de Garçons</h2>
        <input type="hidden" id="garcomId">
        <div class="row-inputs">
          <div class="form-group" style="flex: 2;"><label>Nome *</label><input id="cadGarcomNome" placeholder="Ex.: Joao"></div>
          <div class="form-group"><label>Senha *</label><input type="password" id="cadGarcomSenha" placeholder="mínimo 4 caracteres"></div>
          <div class="form-group" style="max-width: 170px;"><label>Situação</label>
            <select id="cadGarcomAtivo"><option value="1">Ativo</option><option value="0">Bloqueado</option></select>
          </div>
        </div>
        <div class="acoes" style="margin-top: 0;">
          <button class="btn-finalizar" onclick="salvarGarcom()">💾 Salvar Garçom</button>
          <button class="btn-limpar" id="btnCancelarGarcom" style="display: none;" onclick="limparFormGarcom()">Cancelar edição</button>
        </div>
        <div style="overflow-x: auto; margin-top: 12px;">
          <table>
            <thead><tr><th>Nome</th><th>Situação</th><th></th></tr></thead>
            <tbody id="tabelaGarcons"></tbody>
          </table>
        </div>
        <p id="msgGarcom" class="status-msg"></p>
        <p id="avisoGarcons" style="font-size: 0.85rem; color: #666; margin-bottom: 0;"></p>
      </div>

      <div class="card" style="flex-basis: 100%;">
        <h2>📦 Produtos Cadastrados</h2>
        <input id="buscaProd" placeholder="Buscar produto..." oninput="renderEstoque()" style="margin-bottom: 10px;">
        <div style="overflow-x: auto;">
          <table>
            <thead><tr><th>Produto</th><th>Setor</th><th>Preço</th><th>Estoque</th><th>Ajustar</th><th></th></tr></thead>
            <tbody id="tabelaEstoque"></tbody>
          </table>
        </div>
      </div>

    </div>
  </div>
</div>

<!-- ============ MODAL FECHAR MESA ============ -->
<div class="modal-bg" id="modalFechar">
  <div class="modal-box">
    <h3>Fechar mesa <span id="modalMesa"></span></h3>
    <p style="font-size: 1.3rem; font-weight: bold; color: #2e7d32;" id="modalTotal"></p>
    <div class="form-group"><label>Forma de pagamento</label>
      <select id="formaPagamento">
        <option>Dinheiro</option><option>Pix</option><option>Cartao Debito</option><option>Cartao Credito</option>
      </select>
    </div>
    <div class="acoes">
      <button class="btn-finalizar" onclick="confirmarFechamento()">✅ Confirmar</button>
      <button class="btn-limpar" onclick="fecharModal()">Cancelar</button>
    </div>
  </div>
</div>

<script>
let produtos = [];
let comanda = [];
let mesas = [];
let mesaFechando = null;
let gerenteToken = sessionStorage.getItem('gerenteToken') || '';
let garcomToken = sessionStorage.getItem('garcomToken') || '';
let garcomNome = sessionStorage.getItem('garcomNome') || '';
const $ = id => document.getElementById(id);
const moeda = v => 'R$ ' + Number(v).toFixed(2).replace('.', ',');
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

function mostrarStatus(texto, ok) {
  const el = $('status');
  el.textContent = texto;
  el.className = 'status-msg ' + (ok ? 'status-ok' : 'status-erro');
  el.style.display = 'block';
  clearTimeout(el._t);
  el._t = setTimeout(() => el.style.display = 'none', 5000);
}

async function api(url, metodo = 'GET', corpo = null) {
  const headers = {'Content-Type': 'application/json'};
  if (gerenteToken) headers['X-Gerente-Token'] = gerenteToken;
  if (garcomToken) headers['X-Garcom-Token'] = garcomToken;
  const opts = { method: metodo, headers };
  if (corpo) opts.body = JSON.stringify(corpo);
  const r = await fetch(url, opts);
  const d = await r.json().catch(() => ({ ok: false, erro: 'Resposta inválida do servidor' }));
  if (r.status === 401) {
    gerenteToken = '';
    sessionStorage.removeItem('gerenteToken');
    $('painelGerente').style.display = 'none';
    $('portaoGerente').style.display = 'block';
    $('erroSenha').textContent = 'Sessão expirada. Digite a senha novamente.';
    $('erroSenha').style.display = 'block';
  }
  return d;
}

/* ---------- LOGIN DO GARCOM (LANÇAMENTOS) ---------- */
async function carregarGarcons() {
  const lista = await api('/api/garcons');
  if (Array.isArray(lista)) $('listaGarcons').innerHTML = lista.map(n => `<option value="${esc(n)}">`).join('');
}

function erroGarcom(texto) {
  $('erroGarcom').textContent = texto;
  $('erroGarcom').style.display = 'block';
}

async function entrarGarcom() {
  const nome = $('garcomNome').value.trim();
  const senha = $('garcomSenha').value;
  if (!nome) return erroGarcom('Digite seu nome.');
  const d = await api('/api/garcom/login', 'POST', { nome, senha });
  if (!d.ok) return erroGarcom(d.erro);
  garcomToken = d.token;
  garcomNome = d.nome;
  sessionStorage.setItem('garcomToken', garcomToken);
  sessionStorage.setItem('garcomNome', garcomNome);
  $('garcomSenha').value = '';
  $('erroGarcom').style.display = 'none';
  destravarGarcom();
}

function destravarGarcom() {
  $('portaoGarcom').style.display = 'none';
  $('painelGarcom').style.display = 'flex';
  $('garcom').value = garcomNome;
  carregarProdutos();
  renderComanda();
  atualizarContagemMesas();
}

async function sairGarcom() {
  await api('/api/garcom/logout', 'POST');
  garcomToken = '';
  garcomNome = '';
  sessionStorage.removeItem('garcomToken');
  sessionStorage.removeItem('garcomNome');
  comanda = [];
  $('painelGarcom').style.display = 'none';
  $('portaoGarcom').style.display = 'flex';
  renderComanda();
}

function entrarGerente() {
  abrirAba('gerente');
}

async function liberarGerente() {
  const senha = $('senhaGerente').value;
  const d = await api('/api/gerente/login', 'POST', { senha });
  if (!d.ok) { $('erroSenha').textContent = d.erro; $('erroSenha').style.display = 'block'; return; }
  gerenteToken = d.token;
  sessionStorage.setItem('gerenteToken', gerenteToken);
  $('senhaGerente').value = '';
  $('erroSenha').style.display = 'none';
  destravarGerente();
}

function destravarGerente() {
  $('portaoGerente').style.display = 'none';
  $('painelGerente').style.display = 'flex';
  abrirSubAba('ger-vendas');
  carregarProdutos();
  carregarRelatorio();
  carregarCancelamentos();
  prepararCancelamento();
  carregarGarconsGerente();
}

function sairGerente() {
  gerenteToken = '';
  sessionStorage.removeItem('gerenteToken');
  $('painelGerente').style.display = 'none';
  $('portaoGerente').style.display = 'block';
}

function abrirSubAba(nome) {
  document.querySelectorAll('.sub-aba').forEach(b => b.classList.toggle('active', b.dataset.sub === nome));
  document.querySelectorAll('.sub-painel').forEach(p => p.classList.toggle('active', p.id === 'sub-' + nome));
  if (nome === 'ger-estoque') { carregarProdutos(); renderEstoque(); }
  if (nome === 'ger-garcons') carregarGarconsGerente();
  if (nome === 'ger-cancelamentos') { prepararCancelamento(); carregarCancelamentos(); }
  if (nome === 'ger-vendas') carregarRelatorio();
}

function abrirAba(nome) {
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.toggle('active', b.dataset.tela === nome));
  document.querySelectorAll('.tela').forEach(t => t.classList.toggle('active', t.id === 'tela-' + nome));
  if (nome === 'mesas') carregarMesas();
  if (nome === 'gerente') {
    if (gerenteToken) destravarGerente();
    else { $('portaoGerente').style.display = 'block'; $('painelGerente').style.display = 'none'; }
  }
}

/* ---------- PRODUTOS / PDV ---------- */
async function carregarProdutos() {
  produtos = await api('/api/produtos');
  renderBotoes();
  renderEstoque();
}

function reservadoNaComanda(id) {
  return comanda.filter(i => i.produto_id === id).reduce((s, i) => s + i.qtd, 0);
}

function renderBotoes() {
  ['churrasqueira', 'copa'].forEach(setor => {
    $('grid-' + setor).innerHTML = produtos.filter(p => p.setor === setor).map(p => {
      const disp = p.estoque - reservadoNaComanda(p.id);
      return `<button class="btn-produto ${setor}" ${disp <= 0 ? 'disabled' : ''} onclick="addItem(${p.id})">
        <strong>${esc(p.nome)}</strong><span>${moeda(p.preco)}</span>
        <small class="${disp <= 5 ? 'baixo' : ''}">Estoque: ${disp}</small></button>`;
    }).join('') || '<em>Nenhum produto neste setor.</em>';
  });
}

function addItem(id) {
  const p = produtos.find(x => x.id === id);
  if (!p) return;
  if (p.estoque - reservadoNaComanda(id) <= 0) return mostrarStatus('Sem estoque de ' + p.nome, false);
  const obs = $('obs').value.trim();
  const existente = comanda.find(i => i.produto_id === id && i.obs === obs);
  if (existente) existente.qtd++;
  else comanda.push({ produto_id: id, nome: p.nome, preco: p.preco, setor: p.setor, qtd: 1, obs });
  $('obs').value = '';
  renderComanda();
}

function renderComanda() {
  $('comandaMesa').textContent = $('mesa').value.trim() || '---';
  $('comanda').innerHTML = comanda.length ? comanda.map((i, idx) => `<tr>
      <td>${i.qtd}x ${esc(i.nome)}${i.obs ? '<br><small>OBS: ' + esc(i.obs) + '</small>' : ''}</td>
      <td>${moeda(i.preco * i.qtd)}</td></tr>`).join('')
    : '<tr><td>Nenhum item lancado.</td></tr>';
  $('totalComanda').textContent = 'Total: ' + moeda(comanda.reduce((s, i) => s + i.preco * i.qtd, 0));
  renderBotoes();
}

function limparComanda() {
  comanda = [];
  renderComanda();
}

async function enviarPedido() {
  const mesa = $('mesa').value.trim();
  if (!mesa) return mostrarStatus('Informe a mesa / cliente.', false);
  if (!comanda.length) return mostrarStatus('Adicione pelo menos um item.', false);
  $('btnEnviar').disabled = true;
  try {
    const d = await api('/api/pedido', 'POST', { mesa, itens: comanda });
    if (!d.ok) {
      if (d.precisa_garcom) sairGarcom();
      return mostrarStatus(d.erro, false);
    }
    mostrarStatus('Pedido salvo na mesa ' + mesa + '. ' + d.impressao.join(' | '), d.impressao_ok);
    comanda = [];
    await carregarProdutos();
    renderComanda();
    atualizarContagemMesas();
  } catch (e) {
    mostrarStatus('Erro de conexão com o servidor.', false);
  } finally {
    $('btnEnviar').disabled = false;
  }
}

/* ---------- MESAS ---------- */
async function atualizarContagemMesas() {
  mesas = await api('/api/mesas');
  $('qtdMesas').textContent = mesas.length;
  return mesas;
}

async function carregarMesas() {
  await atualizarContagemMesas();
  $('gridMesas').innerHTML = mesas.length ? mesas.map(m => `
    <div class="mesa-card">
      <div>
        <div class="mesa-header"><span class="mesa-nome">Mesa ${esc(m.mesa)}</span><span class="mesa-hora">desde ${esc(m.abertura)}</span></div>
        <div class="mesa-itens">${m.itens.map(i => `
          <div class="mesa-item-row">
            <div class="mesa-item-info">${i.qtd}x ${esc(i.produto_nome)} <small>(${esc(i.hora)})</small>${i.obs ? '<br><small>OBS: ' + esc(i.obs) + '</small>' : ''}</div>
            <span>${moeda(i.preco * i.qtd)}</span>
          </div>`).join('')}</div>
      </div>
      <div>
        <div class="mesa-total">${moeda(m.total)}</div>
        <div class="mesa-acoes">
          <button class="btn-add-mesa" onclick="adicionarNaMesa('${esc(m.mesa)}')">➕ Adicionar</button>
          <button class="btn-fechar-mesa" onclick="abrirFechamento('${esc(m.mesa)}', ${m.total})">💰 Fechar</button>
        </div>
      </div>
    </div>`).join('') : '<div class="card">Nenhuma mesa aberta.</div>';
}

function adicionarNaMesa(mesa) {
  $('mesa').value = mesa;
  renderComanda();
  abrirAba('pedido');
}

function irParaLancamento() {
  if (garcomToken) abrirAba('pedido');
}

function abrirFechamento(mesa, total) {
  mesaFechando = mesa;
  $('modalMesa').textContent = mesa;
  $('modalTotal').textContent = 'Total: ' + moeda(total);
  $('modalFechar').style.display = 'flex';
}

function fecharModal() {
  $('modalFechar').style.display = 'none';
  mesaFechando = null;
}

async function confirmarFechamento() {
  const d = await api('/api/mesas/fechar', 'POST', { mesa: mesaFechando, forma_pagamento: $('formaPagamento').value });
  mostrarStatus(d.ok ? 'Mesa ' + mesaFechando + ' fechada: ' + moeda(d.total) : d.erro, d.ok);
  fecharModal();
  carregarMesas();
  if (gerenteToken) prepararCancelamento();
}

/* ---------- CANCELAR ITENS DAS MESAS ---------- */
async function prepararCancelamento() {
  mesas = await api('/api/mesas');
  if (!Array.isArray(mesas)) return;
  const sel = $('mesaCancelar');
  const escolhida = sel.value;
  sel.innerHTML = '<option value="">-- escolha a mesa --</option>'
    + mesas.map(m => `<option value="${esc(m.mesa)}">Mesa ${esc(m.mesa)} — ${moeda(m.total)}</option>`).join('');
  if (escolhida && mesas.some(m => m.mesa === escolhida)) sel.value = escolhida;
  renderItensCancelar();
}

function renderItensCancelar() {
  const mesa = $('mesaCancelar').value;
  const m = mesas.find(x => x.mesa === mesa);
  if (!m) { $('itensCancelar').innerHTML = ''; return; }
  $('itensCancelar').innerHTML = `
    <table><tbody>${m.itens.map(i => `<tr>
      <td style="width: 34px;"><input type="checkbox" class="chk-cancelar" value="${i.id}" style="width: auto;"></td>
      <td>${i.qtd}x ${esc(i.produto_nome)}${i.obs ? '<br><small>OBS: ' + esc(i.obs) + '</small>' : ''}</td>
      <td><small>${esc(i.setor === 'churrasqueira' ? 'Churrasqueira' : 'Copa')} • ${esc(i.hora)}</small></td>
      <td>${moeda(i.preco * i.qtd)}</td>
    </tr>`).join('')}</tbody></table>
    <div class="acoes"><button class="btn-limpar" style="background:#c62828;" onclick="cancelarSelecionados()">❌ Cancelar itens marcados</button></div>`;
}

async function cancelarSelecionados() {
  const ids = Array.from(document.querySelectorAll('.chk-cancelar:checked')).map(c => Number(c.value));
  if (!ids.length) return avisoCancelar('Marque pelo menos um item.', false);
  if (!confirm('Cancelar ' + ids.length + ' item(ns)? O estoque será devolvido e um cupom será impresso.')) return;
  const mensagens = [];
  for (const id of ids) {
    const d = await api('/api/itens/' + id, 'DELETE');
    mensagens.push(d.ok ? (d.impressao || 'Item cancelado.') : d.erro);
  }
  avisoCancelar(mensagens.join(' | '), true);
  prepararCancelamento();
  carregarProdutos();
  carregarCancelamentos();
}

function avisoCancelar(texto, ok) {
  const el = $('msgCancelar');
  el.textContent = texto;
  el.className = 'status-msg ' + (ok ? 'status-ok' : 'status-erro');
  el.style.display = 'block';
}

/* ---------- CANCELAMENTOS ---------- */
async function carregarCancelamentos() {
  const lista = await api('/api/cancelamentos?data=' + ($('dataRel').value || ''));
  if (!Array.isArray(lista)) return;
  const total = lista.reduce((s, c) => s + c.preco * c.qtd, 0);
  $('totalCancelado').textContent = 'Total cancelado no dia: ' + moeda(total) + ' (' + lista.length + ' item(ns))';
  $('tabelaCancelamentos').innerHTML = lista.map(c => `<tr>
      <td>${esc(c.hora)}</td><td>${esc(c.mesa)}</td><td>${esc(c.produto_nome)}</td>
      <td>${c.qtd}</td><td>${moeda(c.preco * c.qtd)}</td><td>${esc(c.garcom || '-')}</td>
      <td>${c.status === 'CANCELADO' ? 'Item cancelado' : 'Mesa fechada'}</td>
    </tr>`).join('') || '<tr><td colspan="7">Nenhum cancelamento nesta data.</td></tr>';
}

/* ---------- CADASTRO DE GARÇONS ---------- */
async function carregarGarconsGerente() {
  const lista = await api('/api/garcons/lista');
  if (!Array.isArray(lista)) return;
  $('tabelaGarcons').innerHTML = lista.map(g => `<tr>
      <td><strong>${esc(g.nome)}</strong></td>
      <td>${g.ativo ? '<span class="badge-estoque est-ok">Ativo</span>' : '<span class="badge-estoque est-zero">Bloqueado</span>'}</td>
      <td>
        <button class="btn-est" onclick="editarGarcom(${g.id})">✏️ Editar</button>
        <button class="btn-est btn-est-add" onclick="alternarGarcom(${g.id})">${g.ativo ? '🚫 Bloquear' : '✅ Liberar'}</button>
        <button class="btn-est btn-est-del" onclick="excluirGarcom(${g.id})">🗑️</button>
      </td></tr>`).join('') || '<tr><td colspan="3">Nenhum garçom cadastrado.</td></tr>';
  $('avisoGarcons').textContent = lista.length === 0
    ? 'Sem garçons cadastrados: qualquer nome entra com a senha 1234 (modo de teste).'
    : 'Com garçons cadastrados, só entra quem está na lista com a senha dele.';
  window.listaGarcons = lista;
}

function limparFormGarcom() {
  $('garcomId').value = '';
  $('cadGarcomNome').value = '';
  $('cadGarcomSenha').value = '';
  $('cadGarcomAtivo').value = '1';
  $('btnCancelarGarcom').style.display = 'none';
}

function editarGarcom(id) {
  const g = (window.listaGarcons || []).find(x => x.id === id);
  if (!g) return;
  $('garcomId').value = g.id;
  $('cadGarcomNome').value = g.nome;
  $('cadGarcomSenha').value = '';
  $('cadGarcomAtivo').value = g.ativo ? '1' : '0';
  $('btnCancelarGarcom').style.display = 'inline-block';
  window.scrollTo(0, 0);
}

async function salvarGarcom() {
  const id = $('garcomId').value;
  const corpo = {
    nome: $('cadGarcomNome').value,
    senha: $('cadGarcomSenha').value,
    ativo: $('cadGarcomAtivo').value === '1'
  };
  if (!id && !corpo.senha) return mostrarStatus('Informe a senha do garçom.', false);
  const d = await api(id ? '/api/garcons/' + id : '/api/garcons', id ? 'PUT' : 'POST', corpo);
  if (!d.ok) return mostrarStatus(d.erro, false);
  mostrarStatus(id ? 'Garçom atualizado!' : 'Garçom cadastrado!', true);
  limparFormGarcom();
  carregarGarconsGerente();
  carregarGarcons();
}

async function alternarGarcom(id) {
  const g = (window.listaGarcons || []).find(x => x.id === id);
  if (!g) return;
  const d = await api('/api/garcons/' + id, 'PUT', { nome: g.nome, ativo: !g.ativo });
  mostrarStatus(d.ok ? 'Cadastro atualizado.' : d.erro, d.ok);
  carregarGarconsGerente();
  carregarGarcons();
}

async function excluirGarcom(id) {
  const g = (window.listaGarcons || []).find(x => x.id === id);
  if (!g || !confirm('Excluir o garçom "' + g.nome + '"?')) return;
  const d = await api('/api/garcons/' + id, 'DELETE');
  mostrarStatus(d.ok ? 'Garçom excluído.' : d.erro, d.ok);
  carregarGarconsGerente();
  carregarGarcons();
}

/* ---------- PRODUTOS / ESTOQUE ---------- */
function renderEstoque() {
  const termo = $('buscaProd').value.toLowerCase();
  $('tabelaEstoque').innerHTML = produtos.filter(p => p.nome.toLowerCase().includes(termo)).map(p => {
    const cls = p.estoque <= 0 ? 'est-zero' : (p.estoque <= 5 ? 'est-baixo' : 'est-ok');
    return `<tr>
      <td><strong>${esc(p.nome)}</strong></td>
      <td>${p.setor === 'churrasqueira' ? 'Churrasqueira' : 'Copa'}</td>
      <td>${moeda(p.preco)}</td>
      <td><span class="badge-estoque ${cls}">${p.estoque}</span></td>
      <td>
        <button class="btn-est btn-est-del" onclick="ajustarEstoque(${p.id}, -1)">-1</button>
        <button class="btn-est btn-est-add" onclick="ajustarEstoque(${p.id}, 1)">+1</button>
        <button class="btn-est btn-est-add" onclick="ajustarEstoque(${p.id}, 10)">+10</button>
      </td>
      <td>
        <button class="btn-est" onclick="editarProduto(${p.id})">✏️ Editar</button>
        <button class="btn-est btn-est-del" onclick="excluirProduto(${p.id})">🗑️</button>
      </td></tr>`;
  }).join('') || '<tr><td colspan="6">Nenhum produto encontrado.</td></tr>';
}

function limparFormProduto() {
  $('prodId').value = '';
  $('prodNome').value = '';
  $('prodPreco').value = '';
  $('prodEstoque').value = 0;
  $('tituloForm').textContent = 'Cadastrar Produto';
  $('btnCancelarEdicao').style.display = 'none';
}

function editarProduto(id) {
  const p = produtos.find(x => x.id === id);
  $('prodId').value = p.id;
  $('prodNome').value = p.nome;
  $('prodPreco').value = p.preco.toFixed(2).replace('.', ',');
  $('prodSetor').value = p.setor;
  $('prodEstoque').value = p.estoque;
  $('tituloForm').textContent = 'Editar Produto';
  $('btnCancelarEdicao').style.display = 'inline-block';
  window.scrollTo(0, 0);
}

async function salvarProduto() {
  const id = $('prodId').value;
  const corpo = { nome: $('prodNome').value, preco: $('prodPreco').value, setor: $('prodSetor').value, estoque: $('prodEstoque').value };
  const d = await api(id ? '/api/produtos/' + id : '/api/produtos', id ? 'PUT' : 'POST', corpo);
  if (!d.ok) return mostrarStatus(d.erro, false);
  mostrarStatus(id ? 'Produto atualizado!' : 'Produto cadastrado!', true);
  limparFormProduto();
  carregarProdutos();
}

async function excluirProduto(id) {
  const p = produtos.find(x => x.id === id);
  if (!confirm('Excluir "' + p.nome + '"?')) return;
  const d = await api('/api/produtos/' + id, 'DELETE');
  mostrarStatus(d.ok ? 'Produto excluído.' : d.erro, d.ok);
  carregarProdutos();
}

async function ajustarEstoque(id, delta) {
  const d = await api('/api/produtos/' + id + '/estoque', 'POST', { delta });
  if (!d.ok) return mostrarStatus(d.erro, false);
  carregarProdutos();
}

/* ---------- RELATÓRIO ---------- */
async function carregarRelatorio() {
  const r = await api('/api/relatorio?data=' + $('dataRel').value);
  if (!r || r.total_faturado === undefined) return;

  $('kpiFat').textContent = moeda(r.total_faturado);
  $('kpiAberto').textContent = moeda(r.total_aberto);
  $('kpiItens').textContent = r.total_itens;
  const totalSet = r.por_setor.reduce((s, x) => s + x.valor, 0) || 1;
  $('relSetor').innerHTML = r.por_setor.map(s => `
    <div style="margin-bottom: 10px;">${s.setor === 'churrasqueira' ? '🔥 Churrasqueira' : '🧊 Copa / Bebidas'}: <strong>${moeda(s.valor)}</strong>
      <div class="barra-bg"><div class="${s.setor === 'churrasqueira' ? 'barra-fill-churras' : 'barra-fill-copa'}" style="width: ${(s.valor / totalSet * 100).toFixed(0)}%"></div></div>
    </div>`).join('');
  $('relPagamento').innerHTML = r.por_pagamento.map(p => `<tr><td>${esc(p.forma)}</td><td>${moeda(p.valor)}</td></tr>`).join('')
    || '<tr><td>Nenhuma conta fechada nesta data.</td></tr>';
  $('relRanking').innerHTML = r.ranking.map((i, n) => `<tr><td>${n + 1}</td><td>${esc(i.nome)}</td><td>${i.qtd}</td><td>${moeda(i.valor)}</td></tr>`).join('')
    || '<tr><td colspan="4">Sem itens vendidos.</td></tr>';
  carregarCancelamentos();
}

async function imprimirFechamento() {
  const d = await api('/api/relatorio/imprimir', 'POST', { data: $('dataRel').value });
  mostrarStatus(d.mensagem || d.erro, d.ok);
}

/* ---------- INÍCIO ---------- */
$('mesa').addEventListener('input', renderComanda);
$('dataRel').value = '{{ hoje }}';
carregarGarcons();
if (garcomToken) destravarGarcom();
else { $('portaoGarcom').style.display = 'flex'; $('painelGarcom').style.display = 'none'; }
</script>
</body>
</html>
"""


# ==============================================================================
# ROTAS FLASK
# ==============================================================================
@app.route("/")
def index():
    return render_template_string(
        HTML_TEMPLATE,
        modo_simulacao=MODO_SIMULACAO,
        ip_churras=IMPRESSORAS["churrasqueira"]["ip"],
        ip_copa=IMPRESSORAS["copa"]["ip"],
        hoje=datetime.datetime.now().strftime("%Y-%m-%d"),
    )


# ---------- Produtos ----------
def buscar_garcom(nome):
    with get_db() as conn:
        return conn.execute(
            "SELECT * FROM garcons WHERE LOWER(nome) = LOWER(?) AND ativo = 1", (nome,)
        ).fetchone()


def tem_garcons_cadastrados():
    with get_db() as conn:
        return conn.execute("SELECT COUNT(*) AS total FROM garcons").fetchone()["total"] > 0


def garcom_autorizado(nome):
    if not nome:
        return False
    if not tem_garcons_cadastrados():
        return True
    return buscar_garcom(nome) is not None


def token_garcom_valido(nome):
    if not nome:
        return False
    token = (request.headers.get("X-Garcom-Token") or "").strip()
    return bool(token) and TOKENS_GARCON.get(token) == nome


def exigir_garcom():
    return jsonify({"ok": False, "erro": "Acesso restrito. Entre com seu nome e senha."}), 401


def gerente_autorizado():
    return request.headers.get("X-Gerente-Token") == GERENTE_TOKEN


def exigir_gerente():
    return jsonify({"ok": False, "erro": "Acesso restrito. Digite a senha do gerente.",
                    "precisa_senha": True}), 401


@app.route("/api/garcom/login", methods=["POST"])
def api_garcom_login():
    dados = request.get_json(silent=True) or {}
    nome = (dados.get("nome") or "").strip()
    senha = str(dados.get("senha") or "")
    if not nome:
        return jsonify({"ok": False, "erro": "Informe seu nome"}), 400
    if not garcom_autorizado(nome):
        return jsonify({"ok": False, "erro": "Garçom não cadastrado"}), 401
    cadastro = buscar_garcom(nome)
    if not tem_garcons_cadastrados():
        if senha != "1234":
            return jsonify({"ok": False, "erro": "Senha incorreta"}), 401
    else:
        if not cadastro or senha != cadastro["senha"]:
            return jsonify({"ok": False, "erro": "Senha incorreta"}), 401
    token = os.urandom(16).hex()
    TOKENS_GARCON[token] = nome
    return jsonify({"ok": True, "token": token, "nome": nome})


@app.route("/api/garcom/logout", methods=["POST"])
def api_garcom_logout():
    token = (request.headers.get("X-Garcom-Token") or "").strip()
    if token:
        TOKENS_GARCON.pop(token, None)
    return jsonify({"ok": True})


@app.route("/api/gerente/login", methods=["POST"])
def api_gerente_login():
    senha = str((request.get_json(silent=True) or {}).get("senha") or "")
    if senha != SENHA_GERENTE:
        return jsonify({"ok": False, "erro": "Senha incorreta"}), 401
    return jsonify({"ok": True, "token": GERENTE_TOKEN})


@app.route("/api/produtos", methods=["GET"])
def api_listar_produtos():
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM produtos ORDER BY setor, nome").fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/produtos", methods=["POST"])
def api_criar_produto():
    if not gerente_autorizado():
        return exigir_gerente()
    produto, erro = validar_produto(request.get_json(silent=True) or {})
    if erro:
        return jsonify({"ok": False, "erro": erro}), 400
    with get_db() as conn:
        if conn.execute("SELECT id FROM produtos WHERE LOWER(nome) = LOWER(?)", (produto["nome"],)).fetchone():
            return jsonify({"ok": False, "erro": "Já existe um produto com esse nome"}), 400
        cur = conn.execute(
            "INSERT INTO produtos (nome, preco, setor, estoque) VALUES (?, ?, ?, ?)",
            (produto["nome"], produto["preco"], produto["setor"], produto["estoque"]),
        )
        conn.commit()
    return jsonify({"ok": True, "id": cur.lastrowid})


@app.route("/api/produtos/<int:produto_id>", methods=["PUT"])
def api_editar_produto(produto_id):
    if not gerente_autorizado():
        return exigir_gerente()
    produto, erro = validar_produto(request.get_json(silent=True) or {})
    if erro:
        return jsonify({"ok": False, "erro": erro}), 400
    with get_db() as conn:
        if conn.execute("SELECT id FROM produtos WHERE LOWER(nome) = LOWER(?) AND id <> ?",
                        (produto["nome"], produto_id)).fetchone():
            return jsonify({"ok": False, "erro": "Já existe outro produto com esse nome"}), 400
        cur = conn.execute(
            "UPDATE produtos SET nome = ?, preco = ?, setor = ?, estoque = ? WHERE id = ?",
            (produto["nome"], produto["preco"], produto["setor"], produto["estoque"], produto_id),
        )
        conn.commit()
    if cur.rowcount == 0:
        return jsonify({"ok": False, "erro": "Produto não encontrado"}), 404
    return jsonify({"ok": True})


@app.route("/api/produtos/<int:produto_id>", methods=["DELETE"])
def api_excluir_produto(produto_id):
    if not gerente_autorizado():
        return exigir_gerente()
    with get_db() as conn:
        em_aberto = conn.execute(
            "SELECT COUNT(*) AS n FROM pedidos_itens WHERE produto_id = ? AND status = 'ABERTO'", (produto_id,)
        ).fetchone()["n"]
        if em_aberto:
            return jsonify({"ok": False, "erro": "Produto está em mesa aberta; feche a mesa antes"}), 400
        cur = conn.execute("DELETE FROM produtos WHERE id = ?", (produto_id,))
        conn.commit()
    if cur.rowcount == 0:
        return jsonify({"ok": False, "erro": "Produto não encontrado"}), 404
    return jsonify({"ok": True})


@app.route("/api/produtos/<int:produto_id>/estoque", methods=["POST"])
def api_ajustar_estoque(produto_id):
    if not gerente_autorizado():
        return exigir_gerente()
    try:
        delta = int((request.get_json(silent=True) or {}).get("delta", 0))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "erro": "Valor inválido"}), 400
    with get_db() as conn:
        p = conn.execute("SELECT estoque FROM produtos WHERE id = ?", (produto_id,)).fetchone()
        if not p:
            return jsonify({"ok": False, "erro": "Produto não encontrado"}), 404
        novo = max(0, p["estoque"] + delta)
        conn.execute("UPDATE produtos SET estoque = ? WHERE id = ?", (novo, produto_id))
        conn.commit()
    return jsonify({"ok": True, "estoque": novo})


# ---------- Pedidos ----------
@app.route("/api/pedido", methods=["POST"])
def api_pedido():
    dados = request.get_json(silent=True) or {}
    mesa = (dados.get("mesa") or "").strip()
    itens = dados.get("itens") or []
    token = (request.headers.get("X-Garcom-Token") or "").strip()
    garcom = TOKENS_GARCON.get(token, "")
    if not garcom and not tem_garcons_cadastrados():
        garcom = (dados.get("garcom") or "").strip()
    if not garcom:
        return exigir_garcom()
    if not mesa:
        return jsonify({"ok": False, "erro": "Informe a mesa"}), 400
    if not itens:
        return jsonify({"ok": False, "erro": "Pedido sem itens"}), 400

    agora = datetime.datetime.now()
    data_dia = agora.strftime("%Y-%m-%d")
    hora = agora.strftime("%H:%M:%S")
    por_setor = {}

    with get_db() as conn:
        # Soma a quantidade pedida por produto e confere o estoque antes de gravar
        pedido_por_produto = {}
        for item in itens:
            try:
                pid, qtd = int(item["produto_id"]), int(item["qtd"])
            except (KeyError, TypeError, ValueError):
                return jsonify({"ok": False, "erro": "Item inválido no pedido"}), 400
            if qtd <= 0:
                return jsonify({"ok": False, "erro": "Quantidade inválida"}), 400
            pedido_por_produto[pid] = pedido_por_produto.get(pid, 0) + qtd

        produtos_db = {}
        for pid, qtd_total in pedido_por_produto.items():
            p = conn.execute("SELECT * FROM produtos WHERE id = ?", (pid,)).fetchone()
            if not p:
                return jsonify({"ok": False, "erro": "Produto não encontrado (pode ter sido excluído)"}), 400
            if p["estoque"] < qtd_total:
                return jsonify({"ok": False, "erro": f"Estoque insuficiente de {p['nome']} (restam {p['estoque']})"}), 400
            produtos_db[pid] = p

        for item in itens:
            p = produtos_db[int(item["produto_id"])]
            qtd = int(item["qtd"])
            obs = (item.get("obs") or "").strip()
            conn.execute("""
                INSERT INTO pedidos_itens (produto_id, mesa, garcom, produto_nome, preco, qtd, setor, obs, data_dia, hora, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ABERTO')
            """, (p["id"], mesa, garcom, p["nome"], p["preco"], qtd, p["setor"], obs, data_dia, hora))
            conn.execute("UPDATE produtos SET estoque = estoque - ? WHERE id = ?", (qtd, p["id"]))
            por_setor.setdefault(p["setor"], []).append({"nome": p["nome"], "qtd": qtd, "obs": obs})
        conn.commit()

    mensagens, tudo_ok = [], True
    for setor, itens_setor in por_setor.items():
        ok, msg = enviar_para_impressora(setor, mesa, garcom, itens_setor)
        tudo_ok = tudo_ok and ok
        mensagens.append(msg)
    return jsonify({"ok": True, "impressao": mensagens, "impressao_ok": tudo_ok})


# ---------- Mesas ----------
@app.route("/api/garcons", methods=["GET"])
def api_garcons():
    with get_db() as conn:
        rows = conn.execute("SELECT nome FROM garcons WHERE ativo = 1 ORDER BY nome").fetchall()
    return jsonify([r["nome"] for r in rows])


# ---------- Garcons (cadastro na area do gerente) ----------
@app.route("/api/garcons/lista", methods=["GET"])
def api_garcons_lista():
    if not gerente_autorizado():
        return exigir_gerente()
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM garcons ORDER BY nome").fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/garcons", methods=["POST"])
def api_criar_garcom():
    if not gerente_autorizado():
        return exigir_gerente()
    dados = request.get_json(silent=True) or {}
    nome = (dados.get("nome") or "").strip()
    senha = str(dados.get("senha") or "").strip()
    if not nome:
        return jsonify({"ok": False, "erro": "Informe o nome do garçom"}), 400
    if len(senha) < 4:
        return jsonify({"ok": False, "erro": "A senha precisa ter pelo menos 4 caracteres"}), 400
    with get_db() as conn:
        if conn.execute("SELECT id FROM garcons WHERE LOWER(nome) = LOWER(?)", (nome,)).fetchone():
            return jsonify({"ok": False, "erro": "Já existe um garçom com esse nome"}), 400
        cur = conn.execute("INSERT INTO garcons (nome, senha) VALUES (?, ?)", (nome, senha))
        conn.commit()
    return jsonify({"ok": True, "id": cur.lastrowid})


@app.route("/api/garcons/<int:garcom_id>", methods=["PUT"])
def api_editar_garcom(garcom_id):
    if not gerente_autorizado():
        return exigir_gerente()
    dados = request.get_json(silent=True) or {}
    nome = (dados.get("nome") or "").strip()
    senha = str(dados.get("senha") or "").strip()
    ativo = 1 if dados.get("ativo", True) else 0
    if not nome:
        return jsonify({"ok": False, "erro": "Informe o nome do garçom"}), 400
    with get_db() as conn:
        dup = conn.execute(
            "SELECT id FROM garcons WHERE LOWER(nome) = LOWER(?) AND id <> ?", (nome, garcom_id)
        ).fetchone()
        if dup:
            return jsonify({"ok": False, "erro": "Já existe outro garçom com esse nome"}), 400
        if senha:
            if len(senha) < 4:
                return jsonify({"ok": False, "erro": "A senha precisa ter pelo menos 4 caracteres"}), 400
            cur = conn.execute(
                "UPDATE garcons SET nome = ?, senha = ?, ativo = ? WHERE id = ?",
                (nome, senha, ativo, garcom_id),
            )
        else:
            cur = conn.execute(
                "UPDATE garcons SET nome = ?, ativo = ? WHERE id = ?", (nome, ativo, garcom_id)
            )
        conn.commit()
    if cur.rowcount == 0:
        return jsonify({"ok": False, "erro": "Garçom não encontrado"}), 404
    if not ativo:
        for token, dono in list(TOKENS_GARCON.items()):
            if dono.lower() == nome.lower():
                TOKENS_GARCON.pop(token, None)
    return jsonify({"ok": True})


@app.route("/api/garcons/<int:garcom_id>", methods=["DELETE"])
def api_excluir_garcom(garcom_id):
    if not gerente_autorizado():
        return exigir_gerente()
    with get_db() as conn:
        g = conn.execute("SELECT nome FROM garcons WHERE id = ?", (garcom_id,)).fetchone()
        if not g:
            return jsonify({"ok": False, "erro": "Garçom não encontrado"}), 404
        conn.execute("DELETE FROM garcons WHERE id = ?", (garcom_id,))
        conn.commit()
    for token, dono in list(TOKENS_GARCON.items()):
        if dono.lower() == g["nome"].lower():
            TOKENS_GARCON.pop(token, None)
    return jsonify({"ok": True})


@app.route("/api/mesas", methods=["GET"])
def api_mesas():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM pedidos_itens WHERE status = 'ABERTO' ORDER BY data_dia, hora, id"
        ).fetchall()
    mesas = {}
    for r in rows:
        m = mesas.setdefault(r["mesa"], {"mesa": r["mesa"], "abertura": r["hora"][:5], "itens": [], "total": 0.0})
        m["itens"].append(dict(r))
        m["total"] += r["preco"] * r["qtd"]
    for m in mesas.values():
        m["total"] = round(m["total"], 2)
    return jsonify(list(mesas.values()))


@app.route("/api/itens/<int:item_id>", methods=["DELETE"])
def api_cancelar_item(item_id):
    with get_db() as conn:
        item = conn.execute(
            "SELECT * FROM pedidos_itens WHERE id = ? AND status = 'ABERTO'", (item_id,)
        ).fetchone()
        if not item:
            return jsonify({"ok": False, "erro": "Item não encontrado ou já fechado"}), 404
        conn.execute("UPDATE pedidos_itens SET status = 'CANCELADO' WHERE id = ?", (item_id,))
        if item["produto_id"]:
            conn.execute("UPDATE produtos SET estoque = estoque + ? WHERE id = ?", (item["qtd"], item["produto_id"]))
        conn.commit()
    _, msg = enviar_para_impressora(
        item["setor"], item["mesa"], item["garcom"],
        [{"nome": item["produto_nome"], "qtd": item["qtd"], "obs": item["obs"] or ""}],
        cancelamento=True,
    )
    return jsonify({"ok": True, "impressao": msg})


@app.route("/api/mesas/fechar", methods=["POST"])
def api_fechar_mesa():
    dados = request.get_json(silent=True) or {}
    mesa = (dados.get("mesa") or "").strip()
    forma = (dados.get("forma_pagamento") or "Nao informado").strip()
    with get_db() as conn:
        total = conn.execute(
            "SELECT COALESCE(SUM(preco * qtd), 0) AS t FROM pedidos_itens WHERE mesa = ? AND status = 'ABERTO'", (mesa,)
        ).fetchone()["t"]
        cur = conn.execute(
            "UPDATE pedidos_itens SET status = 'FECHADO', forma_pagamento = ? WHERE mesa = ? AND status = 'ABERTO'",
            (forma, mesa),
        )
        conn.commit()
    if cur.rowcount == 0:
        return jsonify({"ok": False, "erro": "Mesa sem itens em aberto"}), 404
    return jsonify({"ok": True, "total": round(total, 2)})


# ---------- Relatório ----------
def data_valida(data_str):
    try:
        datetime.datetime.strptime(data_str, "%Y-%m-%d")
        return data_str
    except (TypeError, ValueError):
        return datetime.datetime.now().strftime("%Y-%m-%d")


@app.route("/api/relatorio", methods=["GET"])
def api_relatorio():
    if not gerente_autorizado():
        return exigir_gerente()
    return jsonify(gerar_dados_relatorio(data_valida(request.args.get("data"))))


@app.route("/api/relatorio/imprimir", methods=["POST"])
def api_imprimir_fechamento():
    if not gerente_autorizado():
        return exigir_gerente()
    data_str = data_valida((request.get_json(silent=True) or {}).get("data"))
    dados = gerar_dados_relatorio(data_str)
    ok, msg = despachar_socket(IMPRESSORAS["caixa"], montar_cupom_fechamento(dados))
    return jsonify({"ok": ok, "mensagem": msg})


@app.route("/api/cancelamentos", methods=["GET"])
def api_cancelamentos():
    if not gerente_autorizado():
        return exigir_gerente()
    data_str = data_valida(request.args.get("data"))
    with get_db() as conn:
        rows = conn.execute("""
            SELECT * FROM pedidos_itens
            WHERE data_dia = ? AND status = 'CANCELADO'
            ORDER BY hora, id
        """, (data_str,)).fetchall()
    return jsonify([dict(r) for r in rows])


# ==============================================================================
# INICIALIZAÇÃO
# ==============================================================================
if __name__ == "__main__":
    print("PDV Espetaria rodando! Acesse http://localhost:5000 (ou http://IP-DESTE-PC:5000 pelo celular)")
    app.run(host="0.0.0.0", port=5000, debug=False)

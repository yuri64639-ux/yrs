import os
import socket
import unicodedata
from datetime import datetime
from flask import Flask, render_template_string, request, jsonify

app = Flask(__name__)

# ==============================================================================
# CONFIGURAÇÕES DAS IMPRESSORAS POR SETOR (REDE / PORTA 9100 - ESC/POS)
# ==============================================================================
MODO_SIMULACAO = True  # Altere para False quando conectar as impressoras reais

IMPRESSORAS = {
    "churrasqueira": {"ip": "192.168.0.201", "porta": 9100, "titulo": "CHURRASQUEIRA / COZINHA"},
    "copa": {"ip": "192.168.0.202", "porta": 9100, "titulo": "COPA / BEBIDAS"}
}

CARDAPIO = [
    {"id": 1, "nome": "Espeto Carne", "preco": 12.00, "setor": "churrasqueira"},
    {"id": 2, "nome": "Espeto Frango", "preco": 10.00, "setor": "churrasqueira"},
    {"id": 3, "nome": "Espeto Medalhao", "preco": 14.00, "setor": "churrasqueira"},
    {"id": 4, "nome": "Espeto Kafta", "preco": 12.00, "setor": "churrasqueira"},
    {"id": 5, "nome": "Espeto Coracao", "preco": 12.00, "setor": "churrasqueira"},
    {"id": 6, "nome": "Queijo Coalho", "preco": 11.00, "setor": "churrasqueira"},
    {"id": 7, "nome": "Pao de Alho", "preco": 9.00, "setor": "churrasqueira"},
    {"id": 8, "nome": "Jantinha Completa", "preco": 22.00, "setor": "churrasqueira"},
    {"id": 9, "nome": "Refrigerante Lata", "preco": 6.00, "setor": "copa"},
    {"id": 10, "nome": "Cerveja Long Neck", "preco": 9.00, "setor": "copa"},
    {"id": 11, "nome": "Cerveja 600ml", "preco": 15.00, "setor": "copa"},
    {"id": 12, "nome": "Agua Mineral", "preco": 4.00, "setor": "copa"}
]

def remover_acentos(texto):
    nfkd = unicodedata.normalize('NFKD', texto)
    return "".join([c for c in nfkd if not unicodedata.combining(c)])

def gerar_ticket_escpos(mesa, garcom, titulo_setor, itens):
    agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    ESC = b'\x1b'
    GS = b'\x1d'

    init = ESC + b'@'
    centro = ESC + b'a\x01'
    esquerda = ESC + b'a\x00'
    negrito_on = ESC + b'E\x01'
    negrito_off = ESC + b'E\x00'
    fonte_dupla = GS + b'!\x11'
    fonte_normal = GS + b'!\x00'
    corte = GS + b'V\x42\x00'

    linhas = [
        init,
        centro,
        negrito_on,
        fonte_dupla,
        f"{remover_acentos(titulo_setor)}\n".encode('ascii', 'ignore'),
        fonte_normal,
        b"================================\n",
        esquerda,
        f"MESA/CLIENTE: {remover_acentos(mesa).upper()}\n".encode('ascii', 'ignore'),
        f"GARCOM: {remover_acentos(garcom).upper()}\n".encode('ascii', 'ignore'),
        f"HORA: {agora}\n".encode('ascii', 'ignore'),
        negrito_off,
        b"--------------------------------\n"
    ]

    for item in itens:
        nome = remover_acentos(item['nome']).upper()
        qtd = item['qtd']
        obs = remover_acentos(item.get('obs', '')).upper()

        linhas.append(negrito_on)
        linhas.append(fonte_dupla)
        linhas.append(f"{qtd}x {nome}\n".encode('ascii', 'ignore'))
        linhas.append(fonte_normal)
        linhas.append(negrito_off)

        if obs:
            linhas.append(f"   OBS: {obs}\n".encode('ascii', 'ignore'))
        linhas.append(b"\n")

    linhas.append(b"================================\n\n\n")
    linhas.append(corte)
    return b"".join(linhas)

def enviar_para_impressora(setor, mesa, garcom, itens):
    config = IMPRESSORAS[setor]
    dados_escpos = gerar_ticket_escpos(mesa, garcom, config["titulo"], itens)

    if MODO_SIMULACAO:
        print(f"\n[SIMULACAO DE IMPRESSAO -> {config['titulo']} ({config['ip']}:{config['porta']})]")
        texto_limpo = dados_escpos.decode('ascii', 'ignore')
        print(texto_limpo)
        return True, "Simulado com sucesso"

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(3.0)
            s.connect((config["ip"], config["porta"]))
            s.sendall(dados_escpos)
        return True, f"Impresso em {config['ip']}"
    except Exception as e:
        return False, f"Erro em {config['titulo']} ({config['ip']}): {str(e)}"

HTML_PAGE = """
<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>PDV Espetaria - Impressao por Setor</title>
  <style>
    * { box-sizing: border-box; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; }
    body { margin: 0; padding: 15px; background-color: #f4f4f9; color: #333; }
    h1 { text-align: center; color: #b71c1c; margin-bottom: 15px; font-size: 1.5rem; }
    .badge-modo { display: block; text-align: center; margin-bottom: 15px; font-size: 0.85rem; }
    .container { display: flex; flex-wrap: wrap; gap: 20px; max-width: 1100px; margin: auto; }
    .card { background: #fff; padding: 18px; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,0.1); flex: 1; min-width: 310px; }
    h2 { margin-top: 0; border-bottom: 2px solid #eee; padding-bottom: 8px; font-size: 1.15rem; }
    .row-inputs { display: flex; gap: 10px; margin-bottom: 12px; }
    .form-group { flex: 1; margin-bottom: 12px; }
    label { display: block; font-weight: bold; margin-bottom: 4px; font-size: 0.9rem; }
    input { width: 100%; padding: 10px; border: 1px solid #ccc; border-radius: 6px; font-size: 1rem; }
    .grid-produtos { display: grid; grid-template-columns: repeat(auto-fill, minmax(135px, 1fr)); gap: 10px; }
    .btn-produto { border-radius: 6px; padding: 12px 8px; cursor: pointer; text-align: center; border: 1px solid #ccc; transition: 0.15s; }
    .btn-produto.churrasqueira { background: #fff3e0; border-color: #ffb74d; }
    .btn-produto.churrasqueira strong { color: #e65100; }
    .btn-produto.copa { background: #e3f2fd; border-color: #64b5f6; }
    .btn-produto.copa strong { color: #1565c0; }
    .btn-produto:active { transform: scale(0.97); }
    .btn-produto strong { display: block; font-size: 0.95rem; }
    .btn-produto span { font-size: 0.85rem; color: #444; }
    .setor-box { margin-top: 15px; border: 1px dashed #999; border-radius: 6px; padding: 10px; }
    .setor-titulo { font-weight: bold; font-size: 0.95rem; margin-bottom: 8px; padding: 4px 8px; border-radius: 4px; }
    .titulo-churras { background: #ffe0b2; color: #bf360c; }
    .titulo-copa { background: #bbdefb; color: #0d47a1; }
    table { width: 100%; border-collapse: collapse; }
    td { padding: 6px 4px; border-bottom: 1px solid #eee; font-size: 0.9rem; }
    .btn-remover { background: #e53935; color: white; border: none; padding: 4px 8px; border-radius: 4px; cursor: pointer; }
    .total-box { font-size: 1.35rem; font-weight: bold; text-align: right; margin-top: 15px; color: #2e7d32; }
    .acoes { display: flex; gap: 10px; margin-top: 15px; }
    .btn-finalizar { flex: 1; background: #2e7d32; color: white; border: none; padding: 12px; font-size: 1rem; border-radius: 6px; cursor: pointer; font-weight: bold; }
    .btn-limpar { background: #757575; color: white; border: none; padding: 12px; font-size: 1rem; border-radius: 6px; cursor: pointer; }
    .status-msg { margin-top: 12px; padding: 10px; border-radius: 6px; display: none; font-size: 0.9rem; }
  </style>
</head>
<body>

  <h1>PDV Espetaria - Impressao Direta por Setor</h1>
  <div class="badge-modo">
    Status: <strong>{{ "MODO SIMULACAO (Saida no Terminal)" if simulacao else "MODO PRODUCAO (Impressoras de Rede Ativas)" }}</strong>
  </div>

  <div class="container">
    <div class="card">
      <div class="row-inputs">
        <div class="form-group">
          <label for="mesa">Mesa / Cliente:</label>
          <input type="text" id="mesa" placeholder="Ex: Mesa 05">
        </div>
        <div class="form-group">
          <label for="garcom">Garcom:</label>
          <input type="text" id="garcom" placeholder="Ex: Joao">
        </div>
      </div>

      <div class="form-group">
        <label for="obs">Observacao do proximo item:</label>
        <input type="text" id="obs" placeholder="Ex: Bem passado, sem cebola...">
      </div>

      <h2>Toque no Produto</h2>
      <div class="grid-produtos" id="lista-produtos"></div>
    </div>

    <div class="card">
      <h2>Resumo do Pedido</h2>

      <div class="setor-box" id="box-churrasqueira" style="display: none;">
        <div class="setor-titulo titulo-churras">CHURRASQUEIRA / COZINHA</div>
        <table><tbody id="lista-churrasqueira"></tbody></table>
      </div>

      <div class="setor-box" id="box-copa" style="display: none;">
        <div class="setor-titulo titulo-copa">COPA / BEBIDAS</div>
        <table><tbody id="lista-copa"></tbody></table>
      </div>

      <p id="aviso-vazio" style="color: #777; text-align: center;">Nenhum item lancado.</p>
      <div class="total-box" id="valor-total">Total: R$ 0,00</div>

      <div class="acoes">
        <button class="btn-finalizar" onclick="enviarPedido()">Enviar para Impressoras</button>
        <button class="btn-limpar" onclick="limparPedido()">Limpar</button>
      </div>

      <div class="status-msg" id="status-msg"></div>
    </div>
  </div>

  <script>
    const cardapio = {{ cardapio | tojson }};
    let pedido = [];

    function renderizarCardapio() {
      const container = document.getElementById("lista-produtos");
      cardapio.forEach(item => {
        const btn = document.createElement("button");
        btn.className = `btn-produto ${item.setor}`;
        btn.innerHTML = `<strong>${item.nome}</strong><span>R$ ${item.preco.toFixed(2).replace('.', ',')}</span>`;
        btn.onclick = () => adicionarItem(item);
        container.appendChild(btn);
      });
    }

    function adicionarItem(produto) {
      const obsInput = document.getElementById("obs");
      const observacao = obsInput.value.trim();
      const chave = `${produto.id}-${observacao}`;

      const existente = pedido.find(p => p.chave === chave);
      if (existente) {
        existente.qtd += 1;
      } else {
        pedido.push({
          chave,
          nome: produto.nome,
          preco: produto.preco,
          setor: produto.setor,
          obs: observacao,
          qtd: 1
        });
      }
      obsInput.value = "";
      atualizarComanda();
    }

    function removerItem(chave) {
      pedido = pedido.filter(item => item.chave !== chave);
      atualizarComanda();
    }

    function atualizarComanda() {
      const tbodyChurras = document.getElementById("lista-churrasqueira");
      const tbodyCopa = document.getElementById("lista-copa");
      tbodyChurras.innerHTML = "";
      tbodyCopa.innerHTML = "";

      let total = 0;
      let temChurras = false;
      let temCopa = false;

      pedido.forEach(item => {
        const subtotal = item.preco * item.qtd;
        total += subtotal;

        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td><strong>${item.qtd}x</strong> ${item.nome}${item.obs ? ` <br><small style="color:#d84315;">(${item.obs})</small>` : ""}</td>
          <td style="text-align:right;">R$ ${subtotal.toFixed(2).replace('.', ',')}</td>
          <td style="text-align:right;"><button class="btn-remover" onclick="removerItem('${item.chave}')">X</button></td>
        `;

        if (item.setor === "churrasqueira") {
          tbodyChurras.appendChild(tr);
          temChurras = true;
        } else {
          tbodyCopa.appendChild(tr);
          temCopa = true;
        }
      });

      document.getElementById("box-churrasqueira").style.display = temChurras ? "block" : "none";
      document.getElementById("box-copa").style.display = temCopa ? "block" : "none";
      document.getElementById("aviso-vazio").style.display = pedido.length === 0 ? "block" : "none";
      document.getElementById("valor-total").innerText = `Total: R$ ${total.toFixed(2).replace('.', ',')}`;
    }

    async function enviarPedido() {
      const mesa = document.getElementById("mesa").value.trim();
      const garcom = document.getElementById("garcom").value.trim() || "Caixa";
      const statusBox = document.getElementById("status-msg");

      if (!mesa) {
        alert("Informe a mesa ou cliente!");
        return;
      }
      if (pedido.length === 0) {
        alert("Adicione pelo menos um item!");
        return;
      }

      statusBox.style.display = "block";
      statusBox.style.background = "#fff9c4";
      statusBox.style.color = "#333";
      statusBox.innerText = "Enviando para os setores...";

      try {
        const resposta = await fetch("/imprimir", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ mesa, garcom, itens: pedido })
        });
        const dados = await resposta.json();

        if (dados.sucesso) {
          statusBox.style.background = "#c8e6c9";
          statusBox.style.color = "#1b5e20";
          statusBox.innerHTML = dados.mensagens.join("<br>");
          pedido = [];
          document.getElementById("mesa").value = "";
          atualizarComanda();
        } else {
          statusBox.style.background = "#ffcdd2";
          statusBox.style.color = "#b71c1c";
          statusBox.innerHTML = dados.mensagens.join("<br>");
        }
      } catch (err) {
        statusBox.style.background = "#ffcdd2";
        statusBox.style.color = "#b71c1c";
        statusBox.innerText = "Erro de comunicacao com o servidor Python.";
      }
    }

    function limparPedido() {
      pedido = [];
      document.getElementById("mesa").value = "";
      document.getElementById("obs").value = "";
      document.getElementById("status-msg").style.display = "none";
      atualizarComanda();
    }

    renderizarCardapio();
  </script>
</body>
</html>
"""

@app.route("/")
def index():
    return render_template_string(HTML_PAGE, cardapio=CARDAPIO, simulacao=MODO_SIMULACAO)

@app.route("/imprimir", methods=["POST"])
def imprimir():
    dados = request.json
    mesa = dados.get("mesa", "Sem Mesa")
    garcom = dados.get("garcom", "Caixa")
    itens = dados.get("itens", [])

    itens_churras = [i for i in itens if i["setor"] == "churrasqueira"]
    itens_copa = [i for i in itens if i["setor"] == "copa"]

    mensagens = []
    tudo_ok = True

    if itens_churras:
        ok, msg = enviar_para_impressora("churrasqueira", mesa, garcom, itens_churras)
        mensagens.append(f"Churrasqueira: {msg}")
        if not ok:
            tudo_ok = False

    if itens_copa:
        ok, msg = enviar_para_impressora("copa", mesa, garcom, itens_copa)
        mensagens.append(f"Copa: {msg}")
        if not ok:
            tudo_ok = False

    return jsonify({"sucesso": tudo_ok, "mensagens": mensagens})

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)

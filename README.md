# PDV Espetaria - Lançamento de Pedidos por Setor

Sistema web desenvolvido em Python (Flask) para lançamento rápido de pedidos em espetarias, com separação automática e impressão térmica direta (protocolo ESC/POS via rede TCP/IP) por setor de produção (**Churrasqueira/Cozinha** e **Copa/Bebidas**).

## Funcionalidades

- **Interface Responsiva:** Funciona em computadores, tablets e celulares conectados na mesma rede local.
- **Separação Automática por Praça:** Itens da churrasqueira e bebidas são divididos visualmente e disparados separadamente.
- **Observações por Item:** Permite registrar ponto da carne ou detalhes específicos para cada item lançado.
- **Impressão Direta ESC/POS (Porta 9100):** Envia comandos nativos de negrito, fonte dupla e guilhotina diretamente para impressoras térmicas de rede (Elgin, Bematech, Epson, etc.).
- **Modo Simulação:** Permite testar toda a operação visualizando os cupons formatados no terminal antes de conectar as impressoras físicas.

## Estrutura do Projeto

- `app.py`: Aplicação principal contendo o servidor Flask, regras de roteamento ESC/POS e interface web.
- `requirements.txt`: Dependências do projeto Python.
- `.gitignore`: Arquivos e pastas ignorados no controle de versão.

## Como Executar

1. **Clone o repositório:**
   ```bash
   git clone https://github.com/seu-usuario/pdv-espetaria.git
   cd pdv-espetaria
   ```

2. **Crie e ative um ambiente virtual (opcional, mas recomendado):**
   ```bash
   python -m venv venv
   # Windows:
   venv\Scripts\activate
   # Linux/Mac:
   source venv/bin/activate
   ```

3. **Instale as dependências:**
   ```bash
   pip install -r requirements.txt
   ```

4. **Execute o sistema:**
   ```bash
   python app.py
   ```

5. **Acesse no navegador:**
   Abra `http://localhost:5000` (ou use o IP local do servidor para acessar pelo celular dos garçons).

## Configurando as Impressoras Reais

1. Fixe os endereços IP de cada impressora térmica no seu roteador (Reserva de DHCP).
2. Abra o arquivo `app.py` e atualize o dicionário `IMPRESSORAS` com os IPs reais:
   ```python
   IMPRESSORAS = {
       "churrasqueira": {"ip": "192.168.0.201", "porta": 9100, "titulo": "CHURRASQUEIRA / COZINHA"},
       "copa": {"ip": "192.168.0.202", "porta": 9100, "titulo": "COPA / BEBIDAS"}
   }
   ```
3. Altere a variável `MODO_SIMULACAO = False`.

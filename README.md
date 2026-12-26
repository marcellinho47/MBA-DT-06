# A Ponte: um agente A2A com MCP por dentro

Dois processos que reservam salas de reunião:

- **`servidor-mcp/`** (porta 7301): servidor MCP com as regras das salas, em Streamable HTTP.
- **`agente/`** (porta 7300): cliente MCP por dentro, servidor A2A v1.0 por fora. Não usa LLM e não conhece regra de sala.

```
cliente A2A ──SendMessage──▶ agente ──tools/call──▶ servidor MCP
            ◀─INPUT_REQUIRED─  (Task) ◀─input_required─  (sem memória)
            ──escolha=...───▶        ──retry, id novo─▶
            ◀──COMPLETED────         ◀────complete─────
```

## Como rodar

Requer Python 3.10 ou superior (testado no 3.12). Os comandos partem da raiz do repositório.

**1. Clonar e instalar**

Linux e macOS:

```bash
git clone https://github.com/marcellinho47/MBA-DT-06.git
cd MBA-DT-06
python3 -m venv .venv
source .venv/bin/activate
pip install .
```

Windows (PowerShell):

```powershell
git clone https://github.com/marcellinho47/MBA-DT-06.git
cd MBA-DT-06
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install .
```

**2. Terminal 1: servidor MCP**

O `REQUEST_STATE_SECRET` é a chave que protege o `requestState`. Gere um valor aleatório e não o versione. Para testar um retry depois de reiniciar o servidor, reinicie **no mesmo terminal**, sem gerar outra chave.

```bash
source .venv/bin/activate
export REQUEST_STATE_SECRET=$(python -c "import secrets; print(secrets.token_hex(32))")
python servidor-mcp/servidor.py
```

```powershell
.venv\Scripts\Activate.ps1
$env:REQUEST_STATE_SECRET = python -c "import secrets; print(secrets.token_hex(32))"
python servidor-mcp/servidor.py
```

O stderr deste terminal mostra uma linha `[mcp] {...}` por request, com método, id e `traceparent`.

**3. Terminal 2: agente**

```bash
source .venv/bin/activate      # PowerShell: .venv\Scripts\Activate.ps1
python agente/agente.py
```

**4. Terminal 3: validador**

Rode com os dois processos recém-iniciados, porque as reservas criadas em uma execução mudam o resultado da seguinte.

```bash
source .venv/bin/activate      # PowerShell: .venv\Scripts\Activate.ps1
python validador/validar.py --agente http://localhost:7300 --mcp http://localhost:7301
```

Variáveis opcionais: `MCP_PORT` (7301), `AGENTE_PORT` (7300), `AGENTE_URL` (URL publicada no card) e `MCP_URL` (`http://localhost:7301/mcp`).

## Onde a ponte acontece

**Na ida**, `ClienteDeSalas.chamar` (`agente/cliente_mcp.py`) chama a tool com `allow_input_required=True`, então o SDK entrega o `input_required` cru em vez de respondê-lo sozinho. `_ler_pausa` extrai dele a chave da pergunta, as opções e o `requestState`. Em seguida, `_pausar` (`agente/ponte.py`) guarda isso em `tarefa.pausa` e muda a Task para `TASK_STATE_INPUT_REQUIRED`, com a linha `alternativas: ...`.

**Na volta**, `continuar` (`agente/ponte.py`) transforma `escolha=<id>` em `accept`, ou `escolha=recusar` em `decline`, e chama `ClienteDeSalas.chamar` com a pausa guardada. É ali que o `tools/call` original se repete com um id novo, levando o `inputResponses` e o `requestState` intacto. Do lado do servidor, quem recebe é `retomar` (`servidor-mcp/servidor.py`).

## Decisões técnicas

- **Proteção do `requestState`:** usa o `RequestStateSecurity` do SDK, que cifra e autentica com AES-256-GCM. A chave vem de `REQUEST_STATE_SECRET`, e o servidor não sobe se ela tiver menos de 32 bytes. Estado adulterado, expirado ou reenviado com outros argumentos recebe `-32602`.
- **Validade:** 15 minutos.
- **Retomada sem memória:** o pedido e as alternativas viajam dentro do `requestState`, e o retry usa só esses valores. Por isso ele funciona depois de um restart do servidor, desde que a chave seja a mesma.
- **Alternativa ocupada durante a pausa:** o servidor pergunta de novo, com a lista atualizada, e a Task volta a `TASK_STATE_INPUT_REQUIRED`.
- **Estado das Tasks:** fica em um dicionário na memória do agente, com uma pausa por Task. `Tarefa.publica()` monta a resposta A2A e não inclui o `requestState`. Reiniciar o agente perde as Tasks.
- **Ids do JSON-RPC:** o agente mantém um único cliente MCP vivo, cujo contador nunca se repete. Isso não é sessão: todo request leva versão e capabilities no `_meta`.
- **Descoberta:** cada Task nova faz `tools/list` e lê `politica://uso` antes do primeiro `tools/call`, com o trace-id recebido no header `traceparent`.
- **A2A sem SDK:** o binding JSON-RPC foi escrito sobre o Starlette, porque só dois métodos são necessários.
- **Formato do `GetTask`:** a Task vem dentro de `result.task`, como em `exemplos/wire/09-a2a-get-task-input-required.json`.
- **Mensagens de erro da tool:** o SDK as prefixa com `Error executing tool <nome>:`, forma aceita pelo enunciado.

## Saída do validador

```
trace-id desta execucao: 2a24368793ff51daf3213be7f61d3ab9
procure esse valor no stderr do servidor MCP para conferir a propagacao do traceparent.

PASS 01 tools/list traz as tres tools
PASS 02 toda tool tem inputSchema de objeto
PASS 03 listar_salas devolve structuredContent e o mesmo JSON em texto
PASS 04 _meta sem protocolVersion devolve -32602 e HTTP 400
PASS 05 _meta sem clientCapabilities devolve -32602 e HTTP 400
PASS 06 tool inexistente e recusada, por -32602 ou por isError
PASS 07 resources/read de politica://uso devolve a politica
PASS 08 resources/read de URI inexistente devolve -32602
PASS 09 sala inexistente devolve isError com a mensagem exata
PASS 10 fora da janela devolve isError com a mensagem exata
PASS 11 duracao acima de 2h devolve isError com a mensagem exata
PASS 12 intervalo invertido devolve isError com a mensagem exata
PASS 13 conflito devolve input_required com inputRequests e requestState
PASS 14 a elicitation e form mode e oferece as alternativas na ordem certa
PASS 15 conflito sem a capability elicitation devolve -32021 e HTTP 400
PASS 16 retry com inputResponses e requestState conclui a reserva
PASS 17 requestState adulterado e rejeitado com -32602
PASS 18 argumentos adulterados no retry nao tomam efeito
PASS 19 recusa conclui sem reservar e sem isError
PASS 20 conflito sem alternativa possivel devolve isError com a mensagem exata

PASS 21 agent card responde 200 no well-known com JSON
PASS 22 o card declara a interface JSON-RPC com url e versao 1.0
PASS 23 o card declara a skill reservar-sala
PASS 24 SendMessage com sala livre conclui a Task
PASS 25 o artifact chama reserva e traz a versao da politica
PASS 26 GetTask devolve id, contextId e estado corrente
PASS 27 SendMessage com sala ocupada pausa a Task
PASS 28 a Task pausada lista as alternativas na ordem certa
PASS 29 escolha fora do enum mantem a Task pausada
PASS 30 a continuacao conclui a Task na sala escolhida
PASS 31 SendMessage em Task terminal e recusado
PASS 32 a recusa termina a Task em CANCELED
PASS 33 duas Tasks pausadas ao mesmo tempo concluem cada uma com a sua reserva
PASS 34 nenhuma resposta A2A carrega o requestState
PASS 35 sala inexistente termina a Task em FAILED com a mensagem da tool
PASS 36 o agente e deterministico: o mesmo pedido produz a mesma pausa

resumo: 36 passaram, 0 falharam, de 36 verificacoes
```

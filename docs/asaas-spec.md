# Manual Técnico — API Asaas v3 (Sandbox)

Fonte anti-alucinação. **Nada neste projeto pode usar endpoint, campo ou evento que não esteja aqui.**
Consultado na documentação oficial em 2026-12-18 (versões `.md` das páginas, que expõem o OpenAPI embutido):

- `https://docs.asaas.com/reference/criar-nova-cobranca.md`
- `https://docs.asaas.com/reference/recuperar-uma-unica-cobranca.md`
- `https://docs.asaas.com/reference/listar-cobrancas.md`
- `https://docs.asaas.com/reference/obter-qr-code-para-pagamentos-via-pix.md`
- `https://docs.asaas.com/reference/criar-novo-cliente.md`
- `https://docs.asaas.com/docs/eventos-de-webhooks.md`
- `https://docs.asaas.com/docs/webhook-para-cobrancas.md`

## 1. Base, autenticação e headers

| Item | Valor |
|---|---|
| Base URL (Sandbox) | `https://api-sandbox.asaas.com` (paths começam em `/v3`) |
| Autenticação | `securitySchemes`: `type: apiKey`, `name: access_token`, `in: header` → header `access_token: <ASAAS_API_KEY>` (sem `Bearer`) |
| User-Agent | Obrigatório nas contas recentes. Exemplo da doc: `NomeDaSuaAplicacao/1.0.0`. Usamos `asaas-payment-ledger-v1` |
| Content-Type | `application/json` em POST |
| GET com body | **Proibido**: o Asaas responde `403` ("chamadas de método GET precisam ter um body vazio") |

Códigos de erro documentados: `400` (validação; corpo `{"errors":[{"code":"...","description":"..."}]}`), `401` (`invalid_access_token`), `403`, `404`.

**Regra de path:** os caminhos são sempre em inglês. O título em português da página ("Criar nova cobrança") é só o nome da operação no OpenAPI. **`/v3/cobranças` NÃO EXISTE.**

## 2. Endpoints usados

| Operação | Método e path | Permissão |
|---|---|---|
| Criar cliente | `POST /v3/customers` | `CUSTOMER:WRITE` |
| Criar cobrança | `POST /v3/payments` | `PAYMENT:WRITE` |
| Consultar cobrança | `GET /v3/payments/{id}` | `PAYMENT:READ` |
| Listar cobranças | `GET /v3/payments` | `PAYMENT:READ` |
| QR Code Pix da cobrança | `GET /v3/payments/{id}/pixQrCode` | `PAYMENT:READ` |

### 2.1 `POST /v3/customers`

Obrigatórios: `name` (string), `cpfCnpj` (string).
Opcionais úteis: `email`, `phone`, `mobilePhone`, `externalReference`, `notificationDisabled` (bool).
Resposta `200`: objeto do cliente com `id` no formato `cus_...`. A API **permite clientes duplicados**: para idempotência, guarde/consulte `externalReference`.

### 2.2 `POST /v3/payments`

Obrigatórios:

| Campo | Tipo | Observação |
|---|---|---|
| `customer` | string | `id` do cliente (`cus_...`) |
| `billingType` | enum | `BOLETO`, `CREDIT_CARD`, `PIX`, `UNDEFINED` |
| `value` | number | Valor em reais. **Ler sempre como `Decimal`, nunca `float`** |
| `dueDate` | date | Formato `YYYY-MM-DD` |

Opcionais úteis: `description` (máx. 500), `externalReference`.
Resposta `200` (`PaymentGetResponseDTO`), campos relevantes: `id` (`pay_...`), `status`, `value`, `netValue`, `billingType`, `dueDate`, `customer`, `invoiceUrl`, `bankSlipUrl`, `externalReference`, `confirmedDate`, `paymentDate`, `clientPaymentDate`.
Notas da doc: criar a cobrança **não** significa pagamento confirmado — acompanhe por webhook. Em Pix de pessoa física, `CONFIRMED` pode ser temporário (bloqueio cautelar de até 72 h) e depois virar `RECEIVED` ou `REFUNDED`.
`netValue` pode não vir preenchido antes da liquidação: se ausente, calcular a partir dos dados do webhook ou do `GET` posterior.

### 2.3 `GET /v3/payments/{id}`

Retorna `PaymentGetResponseDTO` da cobrança. Usado pela conciliação (Fase 6). Sem body na requisição.

### 2.4 `GET /v3/payments`

Query params confirmados na doc: `offset` (inteiro, início da lista), `limit` (inteiro, máx. 100), `customer`, `customerGroupName`, `billingType`, `status`, `subscription`, `installment`.
A resposta segue o padrão de listagem da API: `data` (lista de `PaymentGetResponseDTO`), `totalCount`, `limit`, `offset`, `hasMore`.
Status possíveis (enum `PaymentListRequestPaymentStatus`): `PENDING`, `RECEIVED`, `CONFIRMED`, `OVERDUE`, `REFUNDED`, `RECEIVED_IN_CASH`, `REFUND_REQUESTED`, `REFUND_IN_PROGRESS`, `CHARGEBACK_REQUESTED`, `CHARGEBACK_DISPUTE`, `AWAITING_CHARGEBACK_REVERSAL`, `DUNNING_REQUESTED`, `DUNNING_RECEIVED`, `AWAITING_RISK_ANALYSIS`.
Uso previsto na conciliação: `GET /v3/payments?status=RECEIVED&limit=100` (e `status=CONFIRMED`) para achar cobranças pagas sem webhook.

### 2.5 `GET /v3/payments/{id}/pixQrCode`

Retorna `PaymentPixQrCodeResponseDTO`: `encodedImage` (imagem PNG em Base64), `payload` (Pix Copia e Cola), `expirationDate` (`YYYY-MM-DD HH:MM:SS`), `description`. O QR é dinâmico, de uso único e expira; sem chave Pix na conta, expira às 23:59 do mesmo dia.
Compatível com `PIX`, `BOLETO` e `UNDEFINED` quando Pix estiver habilitado.

**BR Code (`payload`) — Manual de Padrões para Iniciação do Pix v2.11.0 (BCB), seções 2.5 a 2.7, 3.1 e 5.3 (txid):** o `payload` é a string EMV-QRCPS MPM do QR Code (o mesmo conteúdo de um "Pix Copia e Cola"), com campos TLV `id(2)+tamanho(2)+valor`. O projeto **lê** essa string em `app/services/pix_brcode.py` (sem rejeitar a cobrança):

| Campo | Regra validada |
|---|---|
| `00` | Payload Format Indicator = `01` |
| `26`–`51` | template Merchant Account Information com subcampo `00` = GUI `br.gov.bcb.pix` (case-insensitive) |
| `26-01` / `26-25` | chave Pix (QR estático) **ou** URL do QR dinâmico, sem protocolo (`http://`/`https://`) e com até 77 caracteres (seção 2.5.2) |
| `53` / `58` | moeda `986` (BRL) e país `BR` |
| `54` | valor em reais no formato decimal (`19.99`), opcional; exposto como **texto** (não é dinheiro do ledger) |
| `62-05` | `txid`: `***` = não informado; senão `[A-Za-z0-9]`, até 25 no QR estático e 26–35 na cobrança via API Pix |
| `63` | CRC16-CCITT (polinômio `0x1021`, inicial `0xFFFF`) no fim do payload; divergência invalida o BR Code |

Em QR dinâmico, o manual manda ignorar o valor (`54`) e o `62-05` do BR Code em favor do payload JSON da URL; o projeto **não** resolve essa URL (não é endpoint do Asaas) — o `txid` exposto é o do próprio BR Code, e só quando o CRC confere. `expirationDate` fora de `YYYY-MM-DD HH:MM:SS` vira `null` na resposta (`PixQrCodeResponse`).

## 3. Webhooks

### 3.1 Estrutura do payload

```json
{
  "id": "evt_05b708f961d739ea7eba7e4db318f621",
  "event": "PAYMENT_RECEIVED",
  "dateCreated": "2024-06-12 16:45:03",
  "payment": {
    "id": "pay_080225913252",
    "status": "RECEIVED",
    "value": 19.99,
    "netValue": 18.89,
    "billingType": "PIX"
  }
}
```

- `id`: identificador único do evento (`evt_...`) — **chave de idempotência**.
- `event`: nome do evento.
- `dateCreated`: data no formato `YYYY-MM-DD HH:MM:SS` (sem `T`, sem timezone).
- `payment`: objeto do recurso com os mesmos campos do `PaymentGetResponseDTO` (`id` `pay_...`, `value`, `netValue`, `billingType`, `status`, ...).

### 3.2 Semântica de entrega

- Modelo **at-least-once**: o mesmo evento pode chegar mais de uma vez. Trate pelo `id`.
- Para o Asaas, o ciclo é: evento ocorre → envia webhook → aplicação persiste → responde `200` → aplicação processa.
- A documentação de cobranças traz o guia "Como implementar idempotência em Webhooks".
- **Autenticação:** o Asaas envia o header `asaas-access-token` com o valor configurado no painel/cadastro do webhook. A aplicação deve comparar com `ASAAS_WEBHOOK_TOKEN` (tempo constante) e responder `401` se divergir.

### 3.3 Eventos de cobrança relevantes

Fluxo documentado (boleto/Pix/cartão):

- `PAYMENT_CREATED` → `PAYMENT_CONFIRMED` ou `PAYMENT_RECEIVED` → (opcional) `PAYMENT_REFUNDED`
- Chargeback: `PAYMENT_CHARGEBACK_REQUESTED` → `PAYMENT_CHARGEBACK_DISPUTE` → `PAYMENT_AWAITING_CHARGEBACK_REVERSAL` → `PAYMENT_CONFIRMED`/`PAYMENT_RECEIVED` (se ganho) ou `PAYMENT_REFUNDED`
- Recebimento em dinheiro: `PAYMENT_CREATED` → `PAYMENT_RECEIVED` (com `billingType` `RECEIVED_IN_CASH`)
- Eventos fora do fluxo de recebimento: `PAYMENT_DELETED`, `PAYMENT_RESTORED`, `PAYMENT_BANK_SLIP_VIEWED`, `PAYMENT_CHECKOUT_VIEWED`, `PAYMENT_DUNNING_REQUESTED`, `PAYMENT_DUNNING_RECEIVED`

**Diferença obrigatória no ledger:**

| Evento | Significado | Efeito no ledger |
|---|---|---|
| `PAYMENT_CONFIRMED` | Pagamento confirmado; dinheiro **ainda não disponível** | Reconhece receita a receber / obrigação, sem crédito em caixa livre |
| `PAYMENT_RECEIVED` | Liquidação efetiva; valor disponível (menos tarifas) | Baixa o "a receber" e credita o líquido |
| `PAYMENT_REFUNDED` | Estorno | Lançamento compensatório |

## 4. O que NÃO existe ou não funciona no Sandbox

- **`/v3/cobranças`** (com cedilha): não existe. Sempre `/v3/payments`.
- **Webhook direto para `localhost`**: o Asaas está na internet e não alcança `localhost:8000`. Para webhook real é necessário túnel HTTPS público (ex.: `cloudflared tunnel --url http://localhost:8000`) e cadastrar a URL no painel Sandbox. Sem túnel, use `scripts/simulate_webhook.py`.
- **Chave Pix no Sandbox**: criar chave Pix pela API só após conta 100% aprovada e prova de vida; no Sandbox há um fluxo próprio de aprovação de conta. Sem chave cadastrada, o QR Pix expira às 23:59 do mesmo dia.
- **Pagamento de QR Code Pix no Sandbox sem chave cadastrada**: a doc de Sandbox cita erro `404` nesse cenário.
- **`netValue` antes da liquidação**: não confiar nele como valor final de caixa em `PENDING`/`CONFIRMED`.
- **Filtros não confirmados**: `externalReference`, `dateCreated[ge]`, `paymentDate[ge]` não foram confirmados como query params de `GET /v3/payments`; **não usar** na V1. Filtrar por `status`/`limit`/`offset` e filtrar o resto em memória.

## 5. Convenção de dados no nosso banco

- `value`/`netValue` do Asaas → `int` centavos (`1999`), com `ROUND_HALF_UP` via `Decimal(str(x)) * 100`. Ver `app/schemas/payment_schemas.py`.
- `payment_id` = `payment.id` (`pay_...`); `event_id` = `id` do webhook (`evt_...`).
- `dateCreated` do webhook (`YYYY-MM-DD HH:MM:SS`) é gravado como texto ISO ou convertido com `datetime.strptime`; nunca usar `float`/timestamp numérico para dinheiro.

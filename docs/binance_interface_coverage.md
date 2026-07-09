# Binance Interface Coverage

Scope: Binance is the first implementation behind the project's swappable
exchange-adapter boundary. Public market data uses public endpoints. Signed
account, order, and trade access defaults to demo; live requires explicit mode
selection, a live enable flag, a per-write confirmation phrase, configured
notional/leverage limits, and separate live credentials.

## Public Market REST

Implemented:
- `GET /api/v3/exchangeInfo`
- `GET /api/v3/depth`
- `GET /api/v3/aggTrades`
- `GET /api/v3/klines`
- `GET /api/v3/ticker/24hr`

Next:
- `GET /api/v3/uiKlines`
- `GET /api/v3/trades`
- `GET /api/v3/avgPrice`
- `GET /api/v3/ticker/price`
- `GET /api/v3/ticker/bookTicker`

## Public Market WebSocket

Implemented:
- `<symbol>@depth<levels>@100ms`
- `<symbol>@trade`
- `<symbol>@kline_<interval>`

Next:
- `<symbol>@aggTrade`
- `<symbol>@bookTicker`
- `<symbol>@miniTicker`
- `!ticker@arr`

## Demo Account REST

Implemented:
- `GET /api/v3/account`
- `GET /api/v3/openOrders`
- `GET /api/v3/allOrders`
- `GET /api/v3/myTrades`
- `POST /api/v3/order/test`
- `POST /api/v3/order`
- `DELETE /api/v3/openOrders`

Next:
- `GET /api/v3/order`
- `DELETE /api/v3/order`
- `GET /api/v3/rateLimit/order`
- `GET /api/v3/myAllocations`
- `GET /api/v3/myPreventedMatches`

## Historical Data Downloads

Implemented:
- Daily klines zip downloads
- Daily aggregate trades zip downloads
- Daily trades zip downloads

Next:
- Monthly klines zip downloads
- Monthly aggregate trades zip downloads
- Checksum validation
- Dataset manifest and gap report

## Backend Direction

All Binance public REST calls should go through `liang.binance_gateway.BinancePublicRestGateway`. FastAPI routes should normalize gateway responses into stable UI-facing DTOs. Frontend pages should call local API routes only; they should not call Binance directly.

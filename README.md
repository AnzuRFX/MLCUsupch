## Окружение

Python заранее ставить не нужно. [uv](https://docs.astral.sh/uv/) сам скачивает CPython 3.12, создаёт `.venv` и ставит пакеты из `requirements.txt`. Команды запускаются из корня репозитория.

Поставить `uv`, если его ещё нет.

Windows, PowerShell:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

macOS и Linux:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

После установки открой новый терминал: установщик кладёт `uv` в `~/.local/bin`, и текущая сессия его ещё не видит.

Собрать окружение:

```bash
uv python install 3.12
uv venv .venv --python 3.12
uv pip install -r requirements.txt --python .venv
```

`uv python install` скачивает интерпретатор. `uv venv` создаёт `.venv` на этом Python. `uv pip install` ставит зависимости внутрь него. Повторный `uv venv` пересоздаёт папку `.venv` заново.

Активировать его в текущем терминале.

Windows, PowerShell:

```powershell
.venv\Scripts\Activate.ps1
```

macOS и Linux:

```bash
source .venv/bin/activate
```

Те же шаги одним запуском: `powershell -ExecutionPolicy Bypass -File scripts/setup.ps1` или `bash scripts/setup.sh`.

## Описание

Набор столбцов и краткая справка по ним. Ожидаемые целевые переменные: `Days for shipment (scheduled)` - `Days for shipment (real)` (или только `Days for shipment (real)`) и `Days for shipment (scheduled)` == `Days for shipment (real)`

## Заказ

| Столбец | Описание |
| --- | --- |
| `Type` | Тип совершённой транзакции |
| `Order Id` | Код заказа |
| `Order Customer Id` | Код клиента в заказе |
| `order date (DateOrders)` | Дата оформления заказа |
| `Order Status` | Статус заказа: `COMPLETE`, `PENDING`, `CLOSED`, `PENDING_PAYMENT`, `CANCELED`, `PROCESSING`, `SUSPECTED_FRAUD`, `ON_HOLD`, `PAYMENT_REVIEW` |
| `Order Item Id` | Код позиции заказа |
| `Order Item Quantity` | Количество единиц товара в заказе |

## Доставка

| Столбец | Описание |
| --- | --- |
| `Days for shipping (real)` | Фактическое число дней доставки купленного товара |
| `Days for shipment (scheduled)` | Запланированное число дней доставки купленного товара |
| `Delivery Status` | Статус доставки: `Advance shipping`, `Late delivery`, `Shipping canceled`, `Shipping on time` |
| `Late_delivery_risk` | Признак опоздания отправки: `1` — опоздание, `0` — без опоздания |
| `shipping date (DateOrders)` | Точные дата и время отгрузки |
| `Shipping Mode` | Способ доставки: `Standard Class`, `First Class`, `Second Class`, `Same Day` |
| `Market` | Рынок, куда доставляется заказ: `Africa`, `Europe`, `LATAM`, `Pacific Asia`, `USCA` |
| `Order City` | Город назначения заказа |
| `Order Country` | Страна назначения заказа |
| `Order State` | Штат региона, куда доставляется заказ |
| `Order Region` | Регион доставки. Возможные значения: `Southeast Asia`, `South Asia`, `Oceania`, `Eastern Asia`, `West Asia`, `West of USA`, `US Center`, `West Africa`, `Central Africa`, `North Africa`, `Western Europe`, `Northern`, `Caribbean`, `South America`, `East Africa`, `Southern Europe`, `East of USA`, `Canada`, `Southern Africa`, `Central Asia`, `Europe`, `Central America`, `Eastern Europe`, `South of USA` |

## Финансы

| Столбец | Описание |
| --- | --- |
| `Sales` | Сумма продаж |
| `Sales per customer` | Суммарные продажи по клиенту |
| `Benefit per order` | Прибыль с оформленного заказа |
| `Order Profit Per Order` | Прибыль по заказу |
| `Order Item Total` | Итоговая сумма по заказу |
| `Order Item Product Price` | Цена товаров без скидки |
| `Order Item Discount` | Сумма скидки на позицию заказа |
| `Order Item Discount Rate` | Процент скидки на позицию заказа |
| `Order Item Profit Ratio` | Коэффициент прибыли по позиции заказа |

## Клиент

| Столбец | Описание |
| --- | --- |
| `Customer Id` | Идентификатор клиента |
| `Customer Fname` | Имя клиента |
| `Customer Lname` | Фамилия клиента |
| `Customer Email` | Электронная почта клиента |
| `Customer Password` | Замаскированный ключ клиента |
| `Customer Segment` | Сегмент клиента: `Consumer`, `Corporate`, `Home Office` |
| `Customer City` | Город, в котором клиент совершил покупку |
| `Customer Country` | Страна, в которой клиент совершил покупку |
| `Customer State` | Штат магазина, в котором зарегистрирована покупка |
| `Customer Street` | Улица магазина, в котором зарегистрирована покупка |
| `Customer Zipcode` | Почтовый индекс клиента |

## Магазин

| Столбец | Описание |
| --- | --- |
| `Department Id` | Код отдела магазина |
| `Department Name` | Название отдела магазина |
| `Latitude` | Широта расположения магазина |
| `Longitude` | Долгота расположения магазина |

## Товар

| Столбец | Описание |
| --- | --- |
| `Product Card Id` | Код товара |
| `Product Name` | Название товара |
| `Product Description` | Описание товара |
| `Product Price` | Цена товара |
| `Product Image` | Ссылка на страницу просмотра и покупки товара |
| `Product Status` | Наличие на складе: `1` — нет в наличии, `0` — товар доступен |
| `Product Category Id` | Код категории товара |
| `Category Id` | Код категории товара |
| `Category Name` | Название категории товара |
| `Order Item Cardprod Id` | Код товара, полученный через RFID-считыватель |

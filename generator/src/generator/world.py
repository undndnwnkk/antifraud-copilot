import random
from datetime import date, timedelta
from typing import NamedTuple
from uuid import UUID

from generator.models import Card, Client, Device, DeviceType, Merchant, World


class MccInfo(NamedTuple):
    category: str
    weight: int
    avg_check: int
    risky: bool


MCC: dict[str, MccInfo] = {
    "5411": MccInfo("groceries", 25, 1_200_00, False),
    "5812": MccInfo("restaurant", 8, 2_500_00, False),
    "5814": MccInfo("fast_food", 12, 600_00, False),
    "4121": MccInfo("taxi", 8, 500_00, False),
    "4111": MccInfo("transport", 8, 70_00, False),
    "5541": MccInfo("fuel", 6, 2_500_00, False),
    "5912": MccInfo("pharmacy", 5, 900_00, False),
    "5651": MccInfo("clothing", 4, 4_000_00, False),
    "5732": MccInfo("electronics", 3, 25_000_00, True),
    "5815": MccInfo("subscriptions", 5, 400_00, False),
    "5816": MccInfo("games", 3, 1_000_00, True),
    "4511": MccInfo("airlines", 2, 15_000_00, False),
    "7011": MccInfo("hotels", 2, 8_000_00, False),
    "6011": MccInfo("atm", 4, 5_000_00, True),
    "4829": MccInfo("p2p_transfer", 3, 3_000_00, True),
    "6051": MccInfo("crypto", 1, 20_000_00, True),
    "7995": MccInfo("gambling", 1, 2_000_00, True),
}

STORE_NAMES: dict[str, list[str]] = {
    "groceries": ["Свежий день", "Продмаркет", "У дома", "Корзинка"],
    "restaurant": ["Сытый гусь", "Тратто", "Вок-Хаус"],
    "fast_food": ["Шаурма 24", "Бургер Бро", "Пицца Лаб"],
    "taxi": ["ГоТакси", "Быстрокар"],
    "transport": ["ГорТранс", "МетроПэй"],
    "fuel": ["Бензон", "Заправь-ка"],
    "pharmacy": ["Аптека Плюс", "Здравушка"],
    "clothing": ["Модный угол", "ШмотЛаб"],
    "electronics": ["ТехноМир", "Гаджет Шоп"],
    "subscriptions": ["Кинопоток", "Музлайн", "ОблакоДиск"],
    "games": ["ГеймСтор", "ПиксельПлей"],
    "airlines": ["Небо Эйр", "АэроЛайт"],
    "hotels": ["Отель Уют", "Хостел Норд"],
    "atm": ["Банкомат"],
    "p2p_transfer": ["P2P перевод"],
    "crypto": ["КриптоОбмен", "ЧейнПэй"],
    "gambling": ["Лаки Бет", "Спин Казино"],
}

COUNTRY_WEIGHTS: dict[str, int] = {
    "RU": 70,
    "KZ": 6,
    "BY": 4,
    "TR": 5,
    "AE": 4,
    "AM": 3,
    "GE": 3,
    "CN": 3,
    "TH": 2,
}

CITIES: dict[str, list[str]] = {
    "RU": ["Москва", "Санкт-Петербург", "Новосибирск", "Екатеринбург", "Казань", "Челябинск"],
    "KZ": ["Алматы", "Астана", "Шымкент"],
    "BY": ["Минск", "Гомель", "Брест"],
    "TR": ["Стамбул", "Анталья", "Анкара"],
    "AE": ["Дубай", "Абу-Даби"],
    "AM": ["Ереван", "Гюмри"],
    "GE": ["Тбилиси", "Батуми"],
    "CN": ["Пекин", "Шанхай", "Гуанчжоу"],
    "TH": ["Бангкок", "Пхукет"],
}

DEVICE_WEIGHTS: dict[DeviceType, int] = {
    DeviceType.IOS: 50,
    DeviceType.ANDROID: 40,
    DeviceType.WEB: 10,
}

CARD_LIMITS: tuple[int, ...] = (50_000_00, 100_000_00, 300_000_00)

BASE_DATE = date(2026, 1, 1)
CLIENTS_PER_MERCHANT = 20


def build_world(seed: int, n_clients: int) -> World:
    rnd = random.Random(seed)
    merchants = [make_merchant(rnd) for _ in range(max(1, n_clients // CLIENTS_PER_MERCHANT))]
    clients: list[Client] = []
    cards: list[Card] = []
    devices: list[Device] = []
    for _ in range(n_clients):
        device = make_device(rnd)
        devices.append(device)
        client = make_client(rnd, device.id)
        clients.append(client)
        cards.extend(make_card(rnd, client.id) for _ in range(rnd.randint(1, 3)))

    return World(
        clients=tuple(clients),
        cards=tuple(cards),
        merchants=tuple(merchants),
        devices=tuple(devices),
    )


def make_merchant(rnd: random.Random) -> Merchant:
    mcc = weighted_choice(rnd, {code: info.weight for code, info in MCC.items()})
    name = f"{rnd.choice(STORE_NAMES[MCC[mcc].category])} #{rnd.randint(1, 999)}"
    return Merchant(
        id=new_uuid(rnd),
        name=name,
        mcc=mcc,
        country=weighted_choice(rnd, COUNTRY_WEIGHTS),
    )


def make_device(rnd: random.Random) -> Device:
    return Device(id=new_uuid(rnd), type=weighted_choice(rnd, DEVICE_WEIGHTS))


def make_client(rnd: random.Random, device_id: UUID) -> Client:
    country = weighted_choice(rnd, COUNTRY_WEIGHTS)
    return Client(
        id=new_uuid(rnd),
        country=country,
        city=rnd.choice(CITIES[country]),
        registration_date=BASE_DATE - timedelta(days=rnd.randint(30, 1500)),
        device_id=device_id,
    )


def make_card(rnd: random.Random, client_id: UUID) -> Card:
    return Card(
        id=new_uuid(rnd),
        client_id=client_id,
        last4=f"{rnd.randint(0, 9999):04d}",
        limit=rnd.choice(CARD_LIMITS),
    )


def new_uuid(rnd: random.Random) -> UUID:
    return UUID(int=rnd.getrandbits(128))


def weighted_choice[T](rnd: random.Random, weights: dict[T, int]) -> T:
    return rnd.choices(list(weights), weights=list(weights.values()))[0]

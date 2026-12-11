from typing import NamedTuple

from generator.models import DeviceType


class MccInfo(NamedTuple):
    category: str
    weight: int
    avg_check_kopecks: int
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

HOME_COUNTRY = "RU"

CASH_OUT_MCCS: tuple[str, ...] = ("6011", "6051")


class City(NamedTuple):
    timezone: str
    weight: int


HOME_CITIES: dict[str, City] = {
    "Москва": City("Europe/Moscow", 35),
    "Санкт-Петербург": City("Europe/Moscow", 15),
    "Казань": City("Europe/Moscow", 7),
    "Самара": City("Europe/Samara", 6),
    "Екатеринбург": City("Asia/Yekaterinburg", 9),
    "Челябинск": City("Asia/Yekaterinburg", 6),
    "Новосибирск": City("Asia/Novosibirsk", 9),
    "Красноярск": City("Asia/Krasnoyarsk", 7),
    "Владивосток": City("Asia/Vladivostok", 6),
}

COUNTRY_TIMEZONES: dict[str, str] = {
    "RU": "Europe/Moscow",
    "KZ": "Asia/Almaty",
    "BY": "Europe/Minsk",
    "TR": "Europe/Istanbul",
    "AE": "Asia/Dubai",
    "AM": "Asia/Yerevan",
    "GE": "Asia/Tbilisi",
    "CN": "Asia/Shanghai",
    "TH": "Asia/Bangkok",
}

DEVICE_WEIGHTS: dict[DeviceType, int] = {
    DeviceType.IOS: 50,
    DeviceType.ANDROID: 40,
    DeviceType.WEB: 10,
}

CARD_LIMITS_KOPECKS: tuple[int, ...] = (50_000_00, 100_000_00, 300_000_00)

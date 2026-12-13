import clickhouse_connect
from clickhouse_connect.driver.client import Client
from pydantic import SecretStr


def connect(url: str, username: str, password: SecretStr) -> Client:
    return clickhouse_connect.get_client(
        dsn=url, username=username, password=password.get_secret_value()
    )

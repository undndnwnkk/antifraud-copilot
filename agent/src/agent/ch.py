import clickhouse_connect
from clickhouse_connect.driver.client import Client
from pydantic import SecretStr


def connect(
    url: str,
    username: str,
    password: SecretStr,
    *,
    connect_timeout: int,
    send_receive_timeout: int,
) -> Client:
    return clickhouse_connect.get_client(
        dsn=url,
        username=username,
        password=password.get_secret_value(),
        connect_timeout=connect_timeout,
        send_receive_timeout=send_receive_timeout,
        autogenerate_session_id=False,
    )

from generator.models import World
from generator.world import build_world

SEED = 42
N_CLIENTS = 1000


def summary(world: World) -> str:
    clients, cards, merchants = len(world.clients), len(world.cards), len(world.merchants)
    return f"{clients} clients, {cards} cards, {merchants} merchants"


def main() -> None:
    print(summary(build_world(SEED, N_CLIENTS)))


if __name__ == "__main__":
    main()

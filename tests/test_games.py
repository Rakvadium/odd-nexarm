"""The game rules, with a clock the tests move by hand."""

import pytest

from odd_nexarm.games import Game, GameError


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def events() -> list[tuple[str, dict[str, object]]]:
    return []


@pytest.fixture
def game(clock: Clock, events: list[tuple[str, dict[str, object]]]) -> Game:
    return Game("get your die to the middle", turn_s=60, clock=clock, listener=lambda k, d: events.append((k, d)))


def join(game: Game, *names: str) -> dict[str, str]:
    return {name: game.join(name) for name in names}


def test_turns_pass_in_join_order_and_run_out_on_the_clock(game: Game, clock: Clock) -> None:
    tokens = join(game, "red", "blue", "green")
    game.start(game.host_token)
    assert game.turn_holder() == "red"
    clock.now += 59
    assert game.turn_holder() == "red" and round(game.turn_left_s()) == 1
    clock.now += 1
    assert game.turn_holder() == "blue"
    clock.now += 125
    assert game.turn_holder() == "red" and round(game.turn_left_s()) == 55
    game.end_turn(tokens["red"])
    assert game.turn_holder() == "blue" and game.turn_left_s() == 60


def test_only_the_turn_holder_may_move_and_the_refusal_says_whose_turn_it_is(game: Game) -> None:
    tokens = join(game, "red", "blue")
    with pytest.raises(GameError, match="has not started"):
        game.may_move(tokens["red"])
    game.start(game.host_token)
    game.may_move(tokens["red"])
    with pytest.raises(GameError, match="it is red's turn, with 60 s left"):
        game.may_move(tokens["blue"])
    with pytest.raises(GameError, match="not your turn"):
        game.end_turn(tokens["blue"])


def test_a_pause_freezes_the_clock_and_stops_players_but_not_the_referee(game: Game, clock: Clock) -> None:
    tokens = join(game, "red", "blue")
    referee = game.join("ref", role="referee", referee_code=game.referee_code)
    game.start(game.host_token)
    clock.now += 20
    game.pause(referee, "red's die reached the middle")
    clock.now += 500
    assert game.turn_holder() == "red" and round(game.turn_left_s()) == 40
    with pytest.raises(GameError, match="paused"):
        game.may_move(tokens["red"])
    game.may_move(referee)
    game.resume(referee)
    clock.now += 39
    assert game.turn_holder() == "red"
    clock.now += 1
    assert game.turn_holder() == "blue"


def test_only_the_host_or_referee_may_pause_and_joining_as_referee_needs_the_code(game: Game) -> None:
    tokens = join(game, "red")
    with pytest.raises(GameError, match="only the referee or host"):
        game.pause(tokens["red"])
    with pytest.raises(GameError, match="referee code"):
        game.join("sneaky", role="referee", referee_code="guess")
    with pytest.raises(GameError, match="already joined"):
        game.join("red")


def test_private_and_team_messages_reach_only_their_readers(game: Game) -> None:
    red = game.join("red", team="fire")
    blue = game.join("blue", team="fire")
    green = game.join("green", team="water")
    game.say(red, "hello all")
    game.say(red, "psst blue, let's team up", to="blue")
    game.say(green, "water tribe plan", to="team")
    assert [m.text for m in game.messages(blue)] == ["hello all", "psst blue, let's team up"]
    assert [m.text for m in game.messages(green)] == ["hello all", "water tribe plan"]
    assert [m.text for m in game.messages(red, after=1)] == ["psst blue, let's team up"]
    assert len(game.messages(game.host_token)) == 3
    with pytest.raises(GameError, match="no other player named"):
        game.say(red, "hi me", to="red")


def test_a_secret_vote_is_revealed_one_ballot_at_a_time_in_the_order_cast(game: Game) -> None:
    tokens = join(game, "a", "b", "c")
    with pytest.raises(GameError, match="no vote open"):
        game.vote(tokens["a"], "b")
    game.open_vote(game.host_token, "who goes home?", ["a", "b", "c"], ["a", "b", "c"])
    game.vote(tokens["b"], "c")
    game.vote(tokens["a"], "c")
    with pytest.raises(GameError, match="already voted"):
        game.vote(tokens["a"], "b")
    with pytest.raises(GameError, match="vote for one of: a, b"):
        game.vote(tokens["c"], "c")
    game.vote(tokens["c"], "a")
    status = game.status(tokens["a"])["vote"]
    assert status == {"question": "who goes home?", "candidates": ["a", "b", "c"], "you_vote": True,
                      "voted": ["b", "a", "c"]}  # fmt: skip
    assert game.reveal_next(game.host_token) == ("b", "c")
    assert game.tally(game.host_token) == {"a": 1, "b": 0, "c": 2}
    with pytest.raises(GameError, match="only the host"):
        game.reveal_next(tokens["a"])


def test_an_eliminated_player_loses_its_turn_and_never_moves_again(game: Game, clock: Clock) -> None:
    tokens = join(game, "a", "b", "c")
    game.start(game.host_token)
    clock.now += 60
    assert game.turn_holder() == "b"
    game.eliminate(game.host_token, "b")
    assert game.turn_holder() == "c" and game.turn_left_s() == 60
    with pytest.raises(GameError, match="out of the game"):
        game.may_move(tokens["b"])
    clock.now += 60
    assert game.turn_holder() == "a"


def test_nobody_has_the_turn_once_every_player_is_eliminated(game: Game, clock: Clock) -> None:
    join(game, "a")
    game.start(game.host_token)
    game.eliminate(game.host_token, "a")
    clock.now += 60
    assert game.turn_holder() is None and game.turn_left_s() == 0


def test_setting_the_order_mid_game_keeps_the_current_turn_when_it_can(game: Game) -> None:
    join(game, "a", "b", "c")
    game.start(game.host_token, order=["a", "b"])
    game.set_order(game.host_token, ["c", "a"])
    assert game.turn_holder() == "a"
    game.set_order(game.host_token, ["c", "b"])
    assert game.turn_holder() == "c"


def test_every_change_is_reported_to_the_listener(
    game: Game, clock: Clock, events: list[tuple[str, dict[str, object]]]
) -> None:
    tokens = join(game, "a", "b")
    game.start(game.host_token)
    game.say(tokens["a"], "deal?", to="b")
    clock.now += 60
    game.turn_holder()
    kinds = [kind for kind, _ in events]
    assert kinds == ["game_join", "game_join", "game_order", "game_turn", "game_message", "game_turn"]
    assert events[4][1] == {"id": 1, "from": "a", "to": "b", "text": "deal?"}

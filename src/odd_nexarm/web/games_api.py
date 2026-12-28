"""The game endpoints, and the guard that keeps the arm to whoever's turn it is. See "Games" in docs/web.md.

Each request names its player with the `X-Nexarm-Player` header, holding the token it got when it joined. While a
game runs, every motion endpoint asks the guard first, so a player moves the arm only on its turn. Stop is never
guarded. Without a game the guard lets everything through, as before games existed.

When a turn passes, the arm stops, so a long motion one player started cannot carry on into the next player's turn.
"""

import asyncio
import threading
import time
from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from odd_nexarm.games import DEFAULT_TURN_S, Game, GameError, Message

TICK_S = 0.25
"""How often the server checks for a turn that ran out, so it can stop the arm on time."""
MAX_WAIT_S = 120.0

type Header_ = Annotated[str | None, Header(alias="X-Nexarm-Player")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewGame(Strict):
    rules: Annotated[str, Field(min_length=1, max_length=20000)]
    turn_s: Annotated[float, Field(gt=0, le=3600)] = DEFAULT_TURN_S


class Settings(Strict):
    turn_s: Annotated[float, Field(gt=0, le=3600)]


class Join(Strict):
    name: str
    role: Literal["player", "referee"] = "player"
    team: str | None = None
    referee_code: str = ""


class Order(Strict):
    order: list[str] | None = None


class Pause(Strict):
    reason: str = ""


class Say(Strict):
    text: str
    to: str | None = None
    """None for everyone, a player's name for a private message, or "team"."""


class OpenVote(Strict):
    question: str
    voters: list[str]
    candidates: list[str]


class Ballot(Strict):
    candidate: str


class Name(Strict):
    name: str


class GameHost:
    """Keeps at most one game. `on_event` gets every game event, such as for the run recorder. `on_turn` runs each
    time a turn starts, to stop the arm."""

    def __init__(
        self,
        on_event: Callable[[str, dict[str, object]], None] = lambda kind, data: None,
        on_turn: Callable[[], None] = lambda: None,
    ) -> None:
        self.game: Game | None = None
        self._lock = threading.RLock()
        self._on_event = on_event
        self._on_turn = on_turn

    def create(self, rules: str, turn_s: float) -> Game:
        with self._lock:
            if self.game is not None:
                raise HTTPException(409, "a game is already running. End it first.")
            self.game = Game(rules, turn_s, listener=self._listen)
            self._on_event("game_created", {"rules": rules, "turn_s": turn_s})
            return self.game

    def end(self, token: str | None) -> None:
        with self._lock:
            game = self._game()
            self._need_host(game, token)
            self.game = None
            self._on_event("game_ended", {})

    def guard(self, token: Header_ = None) -> None:
        """A FastAPI dependency for the motion endpoints: refuse unless the requester may move the arm now."""
        with self._lock:
            if self.game is None:
                return
            if token is None:
                raise HTTPException(409, "a game is running. Send your player token in the X-Nexarm-Player header.")
            try:
                self.game.may_move(token)
            except GameError as error:
                raise HTTPException(409, str(error)) from error

    def tick(self) -> None:
        with self._lock:
            if self.game is not None:
                self.game.turn_holder()

    async def run_ticker(self) -> None:
        while True:
            await asyncio.to_thread(self.tick)
            await asyncio.sleep(TICK_S)

    def act(self, token: str | None, action: Callable[[Game, str], Any]) -> Any:
        """Run `action` on the game with the requester's token, turning a refusal into a 409. When `action` answers
        nothing, answer with the game's status as the requester sees it."""
        with self._lock:
            game = self._game()
            if token is None:
                raise HTTPException(401, "send your player token in the X-Nexarm-Player header. Join to get one.")
            try:
                answer = action(game, token)
                return game.status(token) if answer is None else answer
            except GameError as error:
                raise HTTPException(409, str(error)) from error

    def _listen(self, kind: str, data: dict[str, object]) -> None:
        self._on_event(kind, data)
        if kind == "game_turn":
            self._on_turn()

    def _game(self) -> Game:
        if self.game is None:
            raise HTTPException(404, "no game is running")
        return self.game

    @staticmethod
    def _need_host(game: Game, token: str | None) -> None:
        if token is None or game.player(token).role != "host":
            raise HTTPException(403, "only the host may do that")


def message_json(message: Message) -> dict[str, object]:
    return {"id": message.id, "from": message.sender, "to": message.to, "text": message.text}


def game_routes(host: GameHost) -> APIRouter:
    router = APIRouter(prefix="/api/game")

    @router.post("")
    def create(request: NewGame) -> dict[str, object]:
        """Start a game. The answer holds the host's token and the referee code; keep both away from players."""
        game = host.create(request.rules, request.turn_s)
        return {"host_token": game.host_token, "referee_code": game.referee_code}

    @router.delete("")
    def end(token: Header_ = None) -> dict[str, object]:
        try:
            host.end(token)
        except GameError as error:
            raise HTTPException(403, str(error)) from error
        return {"ended": True}

    @router.get("")
    def status(token: Header_ = None) -> dict[str, object]:
        return host.act(token, lambda game, me: game.status(me))

    @router.patch("")
    def settings(request: Settings, token: Header_ = None) -> dict[str, object]:
        return host.act(token, lambda game, me: game.set_turn_s(me, request.turn_s))

    @router.post("/join")
    def join(request: Join) -> dict[str, object]:
        def add(game: Game, _: str) -> dict[str, object]:
            token = game.join(request.name, request.role, request.team, request.referee_code)
            return {"token": token, "status": game.status(token)}

        # Joining needs no token yet, so any string stands in for one.
        return host.act("joining", add)

    @router.post("/start")
    def start(request: Order | None = None, token: Header_ = None) -> dict[str, object]:
        """Start the turns, in the order given or else in the order players joined."""
        order = request.order if request else None
        return host.act(token, lambda game, me: game.start(me, order))

    @router.post("/order")
    def order(request: Order, token: Header_ = None) -> dict[str, object]:
        return host.act(token, lambda game, me: game.set_order(me, request.order or []))

    @router.post("/turn/end")
    def end_turn(token: Header_ = None) -> dict[str, object]:
        return host.act(token, lambda game, me: game.end_turn(me))

    @router.get("/turn")
    def wait_for_turn(
        wait_s: Annotated[float, Query(ge=0, le=MAX_WAIT_S)] = 0, token: Header_ = None
    ) -> dict[str, object]:
        """Wait up to `wait_s` for the requester's turn, and answer with the game's status either way."""
        deadline = time.monotonic() + wait_s
        while True:
            status = host.act(token, lambda game, me: game.status(me))
            mine = status["turn"] == status["you"]["name"] and not status["paused"]  # pyright: ignore[reportIndexIssue]
            if mine or time.monotonic() >= deadline:
                return status
            time.sleep(TICK_S)

    @router.post("/pause")
    def pause(request: Pause | None = None, token: Header_ = None) -> dict[str, object]:
        reason = request.reason if request else ""
        return host.act(token, lambda game, me: game.pause(me, reason))

    @router.post("/resume")
    def resume(token: Header_ = None) -> dict[str, object]:
        return host.act(token, lambda game, me: game.resume(me))

    @router.post("/say")
    def say(request: Say, token: Header_ = None) -> dict[str, object]:
        return host.act(token, lambda game, me: message_json(game.say(me, request.text, request.to)))

    @router.get("/messages")
    def messages(after: Annotated[int, Query(ge=0)] = 0, token: Header_ = None) -> dict[str, object]:
        return host.act(token, lambda game, me: {"messages": [message_json(m) for m in game.messages(me, after)]})

    @router.post("/vote/open")
    def open_vote(request: OpenVote, token: Header_ = None) -> dict[str, object]:
        return host.act(
            token, lambda game, me: game.open_vote(me, request.question, request.voters, request.candidates)
        )

    @router.post("/vote")
    def vote(request: Ballot, token: Header_ = None) -> dict[str, object]:
        return host.act(token, lambda game, me: game.vote(me, request.candidate))

    @router.post("/vote/reveal")
    def reveal(token: Header_ = None) -> dict[str, object]:
        def go(game: Game, me: str) -> dict[str, object]:
            ballot = game.reveal_next(me)
            answer: dict[str, object] = {"tally": game.tally(me)}
            answer["ballot"] = None if ballot is None else {"voter": ballot[0], "candidate": ballot[1]}
            return answer

        return host.act(token, go)

    @router.post("/eliminate")
    def eliminate(request: Name, token: Header_ = None) -> dict[str, object]:
        return host.act(token, lambda game, me: game.eliminate(me, request.name))

    return router

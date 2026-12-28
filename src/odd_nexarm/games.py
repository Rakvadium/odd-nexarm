"""Games: several agents sharing one arm, taking turns, talking, and voting.

A game holds the players, whose turn it is, the messages between players, and any vote. It does no I/O. The web
server keeps at most one game and asks it, before every motion, whether the requester may move the arm. The clock is
passed in, so tests run the turns without waiting.

Roles:

- `host`, the person or session running the game. It creates the game, sets the turn order, opens and reveals votes,
  and takes players out. Its token comes back from `Game` itself.
- `referee`, who may pause the game, move the arm at any time, and post announcements. Joining as referee needs the
  referee code the host was given, so a player cannot make itself referee.
- `player`, everyone else. A player may move the arm only on its turn, while the game is not paused.

Messages go to everyone, to one player privately, or to the sender's team. Each player reads only what reaches it.
A vote is secret until the host reveals it, one ballot at a time, in the order they were cast.
"""

import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

DEFAULT_TURN_S = 60.0

type Role = Literal["host", "referee", "player"]
type Listener = Callable[[str, dict[str, object]], None]
"""Called with an event kind and its data each time the game changes, such as a turn starting."""


class GameError(Exception):
    """A request the game refuses. The message says why, in words a player can act on."""


@dataclass
class Player:
    name: str
    role: Role
    token: str
    team: str | None = None
    out: bool = False


@dataclass(frozen=True)
class Message:
    id: int
    at: float
    sender: str
    to: str | None
    """None for everyone, a player's name for a private message, or `team:NAME` for a team."""
    text: str


@dataclass
class Vote:
    question: str
    voters: list[str]
    candidates: list[str]
    ballots: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    """Who voted for whom, in the order they voted."""
    revealed: int = 0


class Game:
    """One game, created by its host. `rules` is shown to everyone who joins. `turn_s` is how long each turn lasts."""

    def __init__(
        self,
        rules: str,
        turn_s: float = DEFAULT_TURN_S,
        clock: Callable[[], float] = time.monotonic,
        listener: Listener = lambda kind, data: None,
    ) -> None:
        if turn_s <= 0:
            raise GameError("turn_s must be more than 0")
        self.rules = rules
        self.turn_s = turn_s
        self.referee_code = secrets.token_urlsafe(8)
        self._clock = clock
        self._listen = listener
        self._players: dict[str, Player] = {}
        self._order: list[str] = []
        self._turn = -1
        """Index into `_order` of the player whose turn it is, or -1 before the game starts."""
        self._turn_ends = 0.0
        self._paused_left: float | None = None
        """Seconds left on the turn while paused, or None while running."""
        self._messages: list[Message] = []
        self._vote: Vote | None = None
        host = self._add("host", "host", None)
        self.host_token = host.token

    # Joining.

    def join(self, name: str, role: Role = "player", team: str | None = None, referee_code: str = "") -> str:
        """Add a player and return its token, which it sends with every request."""
        name = name.strip()
        if not name or len(name) > 40:
            raise GameError("a name needs 1 to 40 characters")
        if name in self._players:
            raise GameError(f"{name} has already joined. Pick another name.")
        if role == "host":
            raise GameError("there is one host, and it made the game")
        if role == "referee" and referee_code != self.referee_code:
            raise GameError("joining as referee needs the referee code from the host")
        player = self._add(name, role, team)
        self._listen("game_join", {"name": name, "role": role, "team": team})
        return player.token

    def player(self, token: str) -> Player:
        for player in self._players.values():
            if secrets.compare_digest(player.token, token):
                return player
        raise GameError("unknown player token. Join the game first.")

    def players(self) -> list[Player]:
        return [p for p in self._players.values() if p.role != "host"]

    # Turns.

    def start(self, token: str, order: list[str] | None = None) -> None:
        """Start the turns, in `order` or else in the order the players joined. Host only."""
        self._need(token, "host")
        names = order if order is not None else [p.name for p in self.players() if p.role == "player"]
        self.set_order(token, names)
        self._begin_turn(0)

    def set_order(self, token: str, names: list[str]) -> None:
        """Set who takes turns, and in what order. Host only. It takes effect from the next turn."""
        self._need(token, "host")
        for name in names:
            if name not in self._players or self._players[name].role != "player":
                raise GameError(f"{name} is not a player in this game")
            if self._players[name].out:
                raise GameError(f"{name} is out of the game")
        if not names:
            raise GameError("the turn order needs at least one player")
        current = self.turn_holder()
        self._order = list(names)
        self._listen("game_order", {"order": list(names)})
        if self._turn >= 0:
            if current in self._order:
                self._turn = self._order.index(current)
            else:
                self._begin_turn(0)

    def set_turn_s(self, token: str, turn_s: float) -> None:
        """Change how long each turn lasts, from the next turn on. Host only."""
        self._need(token, "host")
        if turn_s <= 0:
            raise GameError("turn_s must be more than 0")
        self.turn_s = turn_s
        self._listen("game_turn_s", {"turn_s": turn_s})

    def turn_holder(self) -> str | None:
        """Whose turn it is now, or None before the game starts."""
        self._tick()
        return self._order[self._turn] if 0 <= self._turn < len(self._order) else None

    def turn_left_s(self) -> float:
        self._tick()
        if self._paused_left is not None:
            return self._paused_left
        return max(0.0, self._turn_ends - self._clock()) if self._turn >= 0 else 0.0

    def end_turn(self, token: str) -> None:
        """End the caller's turn early, passing the arm to the next player."""
        player = self.player(token)
        if self.turn_holder() != player.name:
            raise GameError(f"it is not your turn. It is {self.turn_holder() or 'nobody'}'s.")
        if self._paused_left is not None:
            raise GameError("the game is paused")
        self._begin_turn(self._turn + 1)

    @property
    def paused(self) -> bool:
        return self._paused_left is not None

    def pause(self, token: str, reason: str = "") -> None:
        """Freeze the turn clock. Referee or host."""
        who = self._need(token, "referee", "host")
        if self._paused_left is None:
            self._paused_left = self.turn_left_s()
            self._listen("game_pause", {"by": who.name, "reason": reason})

    def resume(self, token: str) -> None:
        """Start the turn clock again where it stopped. Referee or host."""
        who = self._need(token, "referee", "host")
        if self._paused_left is not None:
            self._turn_ends = self._clock() + self._paused_left
            self._paused_left = None
            self._listen("game_resume", {"by": who.name})

    def may_move(self, token: str) -> None:
        """Raise GameError unless the holder of `token` may move the arm now."""
        player = self.player(token)
        if player.role in ("host", "referee"):
            return
        if player.out:
            raise GameError("you are out of the game")
        if self.paused:
            raise GameError("the game is paused. Wait for it to resume.")
        holder = self.turn_holder()
        if holder != player.name:
            if holder is None:
                raise GameError("the game has not started yet")
            raise GameError(f"it is {holder}'s turn, with {self.turn_left_s():.0f} s left. Wait for yours.")

    def _begin_turn(self, index: int) -> None:
        self._turn = index % len(self._order)
        self._turn_ends = self._clock() + self.turn_s
        self._listen("game_turn", {"player": self._order[self._turn], "turn_s": self.turn_s})

    def _tick(self) -> None:
        """Pass the turn on for every turn that ran out since the last look."""
        while self._turn >= 0 and self._paused_left is None and self._clock() >= self._turn_ends:
            ended = self._turn_ends
            self._begin_turn(self._turn + 1)
            self._turn_ends = ended + self.turn_s

    # Messages.

    def say(self, token: str, text: str, to: str | None = None) -> Message:
        """Send `text` to everyone, to the player named `to` privately, or to the sender's team with `to="team"`."""
        sender = self.player(token)
        text = text.strip()
        if not text:
            raise GameError("a message needs some text")
        if len(text) > 1000:
            raise GameError("a message can be at most 1000 characters")
        if to == "team":
            if sender.team is None:
                raise GameError("you are not on a team")
            to = f"team:{sender.team}"
        elif to is not None:
            if to not in self._players or to == sender.name:
                raise GameError(f"there is no other player named {to}")
        message = Message(len(self._messages) + 1, self._clock(), sender.name, to, text)
        self._messages.append(message)
        self._listen("game_message", {"id": message.id, "from": sender.name, "to": to, "text": text})
        return message

    def messages(self, token: str, after: int = 0) -> list[Message]:
        """The messages that reached the holder of `token`, newer than message `after`. The host sees them all."""
        reader = self.player(token)
        return [m for m in self._messages if m.id > after and self._reaches(m, reader)]

    def _reaches(self, message: Message, reader: Player) -> bool:
        if reader.role == "host" or message.to is None or message.sender == reader.name:
            return True
        if message.to.startswith("team:"):
            return reader.team == message.to.removeprefix("team:")
        return message.to == reader.name

    # Votes and players leaving.

    def open_vote(self, token: str, question: str, voters: list[str], candidates: list[str]) -> None:
        """Open a secret vote. Host only. Each voter votes once, for one candidate other than itself."""
        self._need(token, "host")
        for name in [*voters, *candidates]:
            if name not in self._players or self._players[name].role == "host":
                raise GameError(f"{name} is not in this game")
        self._vote = Vote(question, list(voters), list(candidates))
        self._listen("game_vote_open", {"question": question, "voters": voters, "candidates": candidates})

    def vote(self, token: str, candidate: str) -> None:
        voter = self.player(token)
        vote = self._vote
        if vote is None:
            raise GameError("there is no vote open")
        if voter.name not in vote.voters:
            raise GameError("you do not vote in this one")
        if any(name == voter.name for name, _ in vote.ballots):
            raise GameError("you have already voted")
        if candidate not in vote.candidates or candidate == voter.name:
            raise GameError(f"vote for one of: {', '.join(c for c in vote.candidates if c != voter.name)}")
        vote.ballots.append((voter.name, candidate))
        self._listen("game_vote_cast", {"voter": voter.name})

    def reveal_next(self, token: str) -> tuple[str, str] | None:
        """Reveal the next ballot as voter and candidate, or None when all are shown. Host only."""
        self._need(token, "host")
        vote = self._vote
        if vote is None or vote.revealed >= len(vote.ballots):
            return None
        ballot = vote.ballots[vote.revealed]
        vote.revealed += 1
        self._listen("game_vote_reveal", {"voter": ballot[0], "candidate": ballot[1]})
        return ballot

    def tally(self, token: str) -> dict[str, int]:
        """How many votes each candidate got. Host only."""
        self._need(token, "host")
        if self._vote is None:
            raise GameError("there is no vote open")
        counts = dict.fromkeys(self._vote.candidates, 0)
        for _, candidate in self._vote.ballots:
            counts[candidate] += 1
        return counts

    def eliminate(self, token: str, name: str) -> None:
        """Take a player out of the game. It can still read and talk, but never moves the arm again. Host only."""
        self._need(token, "host")
        if name not in self._players or self._players[name].role != "player":
            raise GameError(f"{name} is not a player in this game")
        self._players[name].out = True
        if name in self._order:
            holder = self.turn_holder()
            self._order.remove(name)
            if not self._order:
                self._turn = -1
            elif holder == name:
                self._begin_turn(self._turn)
            elif holder is not None:
                self._turn = self._order.index(holder)
        self._listen("game_out", {"name": name})

    def status(self, token: str) -> dict[str, object]:
        """What the holder of `token` may know about the game now."""
        me = self.player(token)
        vote = self._vote
        return {
            "you": {"name": me.name, "role": me.role, "team": me.team, "out": me.out},
            "rules": self.rules,
            "turn": self.turn_holder(),
            "turn_left_s": round(self.turn_left_s(), 1),
            "turn_s": self.turn_s,
            "paused": self.paused,
            "order": list(self._order),
            "players": [{"name": p.name, "role": p.role, "team": p.team, "out": p.out} for p in self.players()],
            "vote": None
            if vote is None
            else {
                "question": vote.question,
                "candidates": vote.candidates,
                "you_vote": me.name in vote.voters,
                "voted": [name for name, _ in vote.ballots],
            },
        }

    def _add(self, name: str, role: Role, team: str | None) -> Player:
        player = Player(name, role, secrets.token_urlsafe(16), team)
        self._players[name] = player
        return player

    def _need(self, token: str, *roles: Role) -> Player:
        player = self.player(token)
        if player.role not in roles:
            raise GameError(f"only the {' or '.join(roles)} may do that")
        return player

import asyncio
import json
import os
import re
import threading
import time
import uuid

import pydantic
import pytest

from gamecrafters import sdk
from gamecrafters.sdk.memory import memories
from tests.unit import fakes

# The PostgreSQL tests run when this variable holds a connection string.
_POSTGRES_DSN = "AGENT_TEST_POSTGRES_DSN"


@pytest.fixture(name="ada")
def _ada():
    """Returns an owner of the test's own, as PostgreSQL tests share a table."""
    return f"ada-{uuid.uuid4().hex}"


@pytest.fixture(name="bob")
def _bob():
    """Returns another owner of the test's own."""
    return f"bob-{uuid.uuid4().hex}"


@pytest.fixture(name="memory", params=["memory", "file", "postgres"])
def _memory(request, tmp_path, ada, bob):
    match request.param:
        case "memory":
            yield sdk.Memory()
        case "file":
            yield sdk.FileMemory(tmp_path / "memory.json")
        case _:
            dsn = os.environ.get(_POSTGRES_DSN)
            if not dsn:
                pytest.skip(f"{_POSTGRES_DSN} is not set.")
            postgres = pytest.importorskip("gamecrafters.sdk.memory.postgres")
            with postgres.PostgresMemory.connect(dsn) as memory:
                try:
                    yield memory
                finally:
                    memory.clear(owner=ada, namespace=None)
                    memory.clear(owner=bob, namespace=None)


def _fragment(content, owner, **fields):
    return sdk.MemoryFragment(content=content, owner=owner, **fields)


def test_new_memory_is_empty(memory, ada):
    assert memory.list_fragments(owner=ada) == []
    assert memory.list_namespaces(owner=ada) == []
    assert memory.search("anything", owner=ada) == []


def test_add_keeps_fragments_oldest_first(memory, ada):
    later = _fragment("Ada moved to Lyon.", ada, timestamp=300)
    earlier = _fragment("Ada lives in Paris.", ada, timestamp=100, id="b")
    same_second = _fragment("Ada likes tea.", ada, timestamp=100, id="a")

    memory.add(later, earlier)
    memory.add(same_second)

    assert memory.list_fragments(owner=ada) == [same_second, earlier, later]


def test_add_replaces_a_fragment_with_the_same_id(memory, ada):
    fragment = _fragment("Ada is vegetarian.", ada, metadata={"source": "chat"})
    memory.add(fragment)

    corrected = fragment.model_copy(update={"content": "Ada is vegan."})
    memory.add(corrected)

    assert memory.list_fragments(owner=ada) == [corrected]


def test_add_refuses_values_that_are_not_fragments(memory, ada):
    fragment = _fragment("Ada is vegetarian.", ada)

    with pytest.raises(TypeError, match="got dict"):
        memory.add(fragment, {"content": "Ada is vegan.", "owner": ada})

    assert memory.list_fragments(owner=ada) == []


def test_owners_and_namespaces_keep_fragments_apart(memory, ada, bob):
    diet = _fragment("Ada is vegetarian.", ada, timestamp=100)
    trip = _fragment("Ada visits Rome.", ada, namespace="plans", timestamp=200)
    bobs = _fragment("Bob is vegetarian.", bob, timestamp=300)
    memory.add(diet, trip, bobs)

    assert memory.list_fragments(owner=ada) == [diet]
    assert memory.list_fragments(owner=ada, namespace="plans") == [trip]
    assert memory.list_fragments(owner=ada, namespace=None) == [diet, trip]
    assert memory.list_fragments(owner=bob) == [bobs]
    assert memory.list_namespaces(owner=ada) == ["default", "plans"]
    assert memory.list_namespaces(owner=bob) == ["default"]


def test_search_finds_the_owner_fragments_with_a_word_of_the_query(
    memory, ada, bob
):
    diet = _fragment("Ada is vegetarian.", ada)
    memory.add(
        diet,
        _fragment("Ada lives in Paris.", ada),
        _fragment("Bob is vegetarian.", bob),
    )

    (match,) = memory.search("vegetarian dinner", owner=ada)

    assert match.fragment == diet
    assert match.score > 0


def test_search_returns_the_newest_of_equal_matches_within_the_limit(
    memory, ada
):
    oldest, middle, newest = (
        _fragment("Ada drinks tea.", ada, timestamp=timestamp)
        for timestamp in (100, 200, 300)
    )
    memory.add(oldest, middle, newest)

    found = memory.search("tea", owner=ada, limit=2)
    between = memory.search("tea", owner=ada, after=100, before=300)

    assert [match.fragment for match in found] == [newest, middle]
    # The time range leaves out both of its ends.
    assert [match.fragment for match in between] == [middle]


def test_search_of_no_namespace_searches_every_namespace(memory, ada):
    trip = _fragment("Ada visits Rome in May.", ada, namespace="plans")
    memory.add(_fragment("Ada likes Rome.", ada, timestamp=1), trip)

    in_plans = memory.search("May", owner=ada, namespace="plans")
    anywhere = memory.search("Rome", owner=ada, namespace=None)

    assert [match.fragment for match in in_plans] == [trip]
    assert len(anywhere) == 2


def test_delete_deletes_a_fragment_of_the_owner_only(memory, ada, bob):
    fragment = _fragment("Ada is vegetarian.", ada)
    memory.add(fragment)

    assert not memory.delete(fragment.id, owner=bob)
    assert not memory.delete(fragment.id, owner=ada, namespace="plans")
    assert memory.list_fragments(owner=ada) == [fragment]
    assert memory.delete(fragment.id, owner=ada, namespace="default")
    assert not memory.delete(fragment.id, owner=ada)
    assert memory.list_fragments(owner=ada) == []


def test_clear_deletes_a_namespace_or_all_of_an_owner_fragments(
    memory, ada, bob
):
    trip = _fragment("Ada visits Rome.", ada, namespace="plans")
    bobs = _fragment("Bob is vegetarian.", bob)
    memory.add(
        _fragment("Ada is vegetarian.", ada),
        _fragment("Ada lives in Paris.", ada),
        trip,
        bobs,
    )

    assert memory.clear(owner=ada) == 2
    assert memory.list_fragments(owner=ada, namespace=None) == [trip]
    assert memory.clear(owner=ada, namespace=None) == 1
    assert memory.clear(owner=ada, namespace=None) == 0
    assert memory.list_fragments(owner=bob) == [bobs]


def test_memory_shares_no_data_with_the_fragments_it_gets(memory, ada):
    fragment = _fragment("Ada is vegetarian.", ada, metadata={"tags": ["food"]})
    memory.add(fragment)

    fragment.metadata["tags"].append("added after")
    memory.list_fragments(owner=ada)[0].metadata["tags"].append("changed")

    assert memory.list_fragments(owner=ada)[0].metadata == {"tags": ["food"]}


def test_memory_takes_fragments_from_many_threads_at_once(memory, ada):
    def add_five(thread):
        for number in range(5):
            memory.add(_fragment(f"Fact {thread}-{number}.", ada))

    threads = [
        threading.Thread(target=add_five, args=(thread,)) for thread in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(memory.list_fragments(owner=ada)) == 20


def test_list_namespaces_of_no_owner_lists_every_owner_namespaces(tmp_path):
    for memory in (sdk.Memory(), sdk.FileMemory(tmp_path / "memory.json")):
        memory.add(
            _fragment("Ada visits Rome.", "ada", namespace="plans"),
            _fragment("Bob is vegetarian.", "bob", namespace="diet"),
            _fragment("Bob visits Oslo.", "bob", namespace="plans"),
        )

        assert memory.list_namespaces() == ["diet", "plans"]


def test_memory_starts_with_the_fragments_given():
    fragment = _fragment("Ada is vegetarian.", "ada")

    memory = sdk.Memory([fragment])

    assert memory.list_fragments(owner="ada") == [fragment]


def test_fragment_defaults_to_a_random_id_and_the_current_time():
    before = int(time.time())
    first = _fragment("Ada is vegetarian.", "ada")
    second = _fragment("Ada is vegetarian.", "ada")
    after = int(time.time())

    assert re.fullmatch(r"[0-9a-f]{32}", first.id)
    assert first.id != second.id
    assert before <= first.timestamp <= after
    assert first.namespace == memories.DEFAULT_NAMESPACE == "default"
    assert first.metadata == {}


@pytest.mark.parametrize(
    "fields",
    [
        {"content": "", "owner": "ada"},
        {"content": "Ada is vegetarian.", "owner": ""},
        {"content": "Ada is vegetarian.", "owner": "ada", "namespace": ""},
        {"content": "Ada is vegetarian.", "owner": "ada", "topic": "food"},
    ],
)
def test_fragment_refuses_invalid_fields(fields):
    with pytest.raises(pydantic.ValidationError):
        sdk.MemoryFragment(**fields)


def test_fragment_cannot_change():
    fragment = _fragment("Ada is vegetarian.", "ada")

    with pytest.raises(pydantic.ValidationError, match="frozen"):
        fragment.content = "Ada is vegan."


def test_search_ranks_rare_words_above_common_ones():
    memory = sdk.Memory(
        [
            _fragment("Ada likes jazz.", "ada", timestamp=1),
            _fragment("Ada likes tea.", "ada", timestamp=2),
            _fragment("Ada likes long walks.", "ada", timestamp=3),
        ]
    )

    found = memory.search("What jazz does Ada like?", owner="ada", limit=5)

    # Every fragment has "ada", and only one has "jazz".
    assert [match.fragment.content for match in found] == [
        "Ada likes jazz.",
        "Ada likes tea.",
        "Ada likes long walks.",
    ]
    assert found[0].score > found[1].score > found[2].score


def test_search_ranks_short_fragments_above_long_ones_with_the_word():
    memory = sdk.Memory(
        [
            _fragment("Ada drinks tea every single morning.", "ada"),
            _fragment("Ada drinks tea.", "ada"),
        ]
    )

    found = memory.search("tea", owner="ada")

    assert [match.fragment.content for match in found] == [
        "Ada drinks tea.",
        "Ada drinks tea every single morning.",
    ]


def test_search_ignores_case_and_punctuation():
    memory = sdk.Memory([_fragment("Ada's favourite café: Le Procope!", "ada")])

    assert len(memory.search("CAFÉ", owner="ada")) == 1
    assert len(memory.search("procope?", owner="ada")) == 1


def test_search_of_a_query_without_words_matches_nothing():
    memory = sdk.Memory([_fragment("Ada is vegetarian.", "ada")])

    assert memory.search("?!", owner="ada") == []


def test_search_refuses_a_limit_below_1():
    with pytest.raises(ValueError, match="limit must be at least 1, got 0"):
        sdk.Memory().search("tea", owner="ada", limit=0)


def test_file_memory_keeps_fragments_in_a_json_file(tmp_path):
    path = tmp_path / "memories" / "ada.json"
    fragment = _fragment("Ada is vegetarian.", "ada", id="f1", timestamp=100)

    sdk.FileMemory(path).add(fragment)

    assert json.loads(path.read_text(encoding="utf-8")) == {
        "schema_version": 1,
        "fragments": [
            {
                "id": "f1",
                "content": "Ada is vegetarian.",
                "owner": "ada",
                "namespace": "default",
                "timestamp": 100,
                "metadata": {},
            }
        ],
    }
    assert sorted(item.name for item in path.parent.iterdir()) == [
        "ada.json",
        "ada.json.lock",
    ]
    # Another memory on the file, as in another process, reads it.
    assert sdk.FileMemory(path).list_fragments(owner="ada") == [fragment]


def test_file_memory_times_out_while_another_holder_has_the_lock(tmp_path):
    path = tmp_path / "memory.json"
    holder = sdk.FileMemory(path)
    waiter = sdk.FileMemory(path, lock_timeout=0.05)

    with holder._locked():  # pylint: disable=protected-access
        with pytest.raises(TimeoutError, match="Could not lock"):
            waiter.list_fragments(owner="ada")

    assert waiter.list_fragments(owner="ada") == []


def _tools(memory, **options):
    """Returns the memory tools of Ada's profile, by name."""
    tools = sdk.memory_tools(
        memory, owner="ada", namespace="profile", **options
    )
    return {tool.name: tool for tool in tools}


def test_memory_tools_save_search_and_delete():
    tools = _tools(sdk.Memory())

    assert list(tools) == ["save_memory", "search_memory", "delete_memory"]
    assert {
        name: tool.definition()["function"]["parameters"]["required"]
        for name, tool in tools.items()
    } == {
        "save_memory": ["content"],
        "search_memory": ["query"],
        "delete_memory": ["id"],
    }
    assert {name: tool.metadata for name, tool in tools.items()} == {
        "save_memory": sdk.ToolMetadata(risk_level="medium", category="memory"),
        "search_memory": sdk.ToolMetadata(risk_level="low", category="memory"),
        "delete_memory": sdk.ToolMetadata(risk_level="high", category="memory"),
    }


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"owner": ""}, "owner must not be empty"),
        ({"owner": "ada", "namespace": ""}, "namespace must not be empty"),
        ({"owner": "ada", "limit": 0}, "limit must be at least 1, got 0"),
    ],
)
def test_memory_tools_refuse_options_that_cannot_work(options, message):
    with pytest.raises(ValueError, match=message):
        sdk.memory_tools(sdk.Memory(), **options)


def test_save_memory_saves_a_fragment_of_the_owner_namespace():
    memory = sdk.Memory()

    saved = _tools(memory)["save_memory"].call({"content": "Ada is vegan."})

    (fragment,) = memory.list_fragments(owner="ada", namespace="profile")
    assert saved == {"id": fragment.id}
    assert fragment.content == "Ada is vegan."


def test_search_memory_gives_the_model_matches_with_their_time():
    fragment = _fragment(
        "Ada is vegan.", "ada", namespace="profile", timestamp=1_700_000_000
    )
    memory = sdk.Memory(
        [fragment, _fragment("Ada is vegan.", "ada", namespace="plans")]
    )

    found = _tools(memory)["search_memory"].call({"query": "vegan"})

    assert found == [
        {
            "id": fragment.id,
            "content": "Ada is vegan.",
            "saved_at": "2023-11-14T22:13:20+00:00",
        }
    ]
    assert _tools(memory)["search_memory"].call({"query": "jazz"}) == []


def test_delete_memory_deletes_only_the_owner_fragments_in_its_namespace():
    profile = _fragment("Ada is vegan.", "ada", namespace="profile")
    plans = _fragment("Ada visits Rome.", "ada", namespace="plans")
    bobs = _fragment("Bob is vegan.", "bob", namespace="profile")
    memory = sdk.Memory([profile, plans, bobs])
    delete = _tools(memory)["delete_memory"]

    assert delete.call({"id": plans.id}) == {"deleted": False}
    assert delete.call({"id": bobs.id}) == {"deleted": False}
    assert delete.call({"id": profile.id}) == {"deleted": True}
    assert memory.list_fragments(owner="ada", namespace=None) == [plans]


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("save_memory", {}),
        ("save_memory", {"content": "  "}),
        ("search_memory", {"query": 3}),
        ("delete_memory", {"id": None}),
    ],
)
def test_memory_tools_refuse_invalid_arguments(name, arguments):
    with pytest.raises(
        ValueError, match=f"Invalid arguments for tool '{name}'"
    ):
        _tools(sdk.Memory())[name].call(arguments)


def test_run_saves_and_searches_memories_through_the_tools():
    memory = sdk.Memory()
    runner, fake = fakes.runner(
        fakes.calls_tools(
            fakes.tool_call(
                "call-1", "save_memory", '{"content": "Ada is vegetarian."}'
            )
        ),
        fakes.answer("Noted."),
        fakes.calls_tools(
            fakes.tool_call(
                "call-2", "search_memory", '{"query": "vegetarian"}'
            )
        ),
        fakes.answer("You are vegetarian."),
    )
    assistant = sdk.Agent(
        name="assistant",
        model=fakes.MODEL,
        tools=sdk.memory_tools(memory, owner="ada"),
    )

    runner.run(assistant, "I am vegetarian.")
    # A new conversation, without a session, finds what the first one saved.
    result = runner.run(assistant, "What do I eat?")

    (fragment,) = memory.list_fragments(owner="ada")
    assert fragment.content == "Ada is vegetarian."
    assert json.loads(fake.requests[1]["messages"][-1]["content"]) == {
        "id": fragment.id
    }
    found = json.loads(fake.requests[3]["messages"][-1]["content"])
    assert [match["content"] for match in found] == ["Ada is vegetarian."]
    assert result.final_output == "You are vegetarian."


def test_arun_runs_the_memory_tools():
    memory = sdk.Memory([_fragment("Ada is vegetarian.", "ada")])
    runner, fake = fakes.runner(
        fakes.calls_tools(
            fakes.tool_call(
                "call-1", "search_memory", '{"query": "vegetarian"}'
            )
        ),
        fakes.answer("You are vegetarian."),
    )
    assistant = sdk.Agent(
        name="assistant",
        model=fakes.MODEL,
        tools=sdk.memory_tools(memory, owner="ada"),
    )

    result = asyncio.run(runner.arun(assistant, "What do I eat?"))

    found = json.loads(fake.requests[1]["messages"][-1]["content"])
    assert [match["content"] for match in found] == ["Ada is vegetarian."]
    assert result.final_output == "You are vegetarian."

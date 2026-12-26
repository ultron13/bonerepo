"""Every row to somebody, and none to two."""

from pathlib import Path

import pytest

from plimsoll_contracts import data
from plimsoll_contracts.data import (
    DataProblem,
    DataSet,
    Distribution,
    Share,
    SharedOut,
    check,
    share_out,
)
from plimsoll_contracts.jmx import parse_plan

PATH = "data/users.csv"
NAMES = ("username", "password")


def _file(root: Path, text: str) -> Path:
    file = root / PATH
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(text.encode())
    return file


def _accounts(count: int) -> str:
    return "username,password\n" + "".join(f"user{n},s{n}\n" for n in range(count))


def _reads(**how: object) -> DataSet:
    given: dict[str, object] = {
        "filename": PATH,
        "names": NAMES,
        "ignores_first_line": True,
        "recycles": True,
    }
    return DataSet(**{**given, **how})  # type: ignore[arg-type]


def _shares(allocation: list[int]) -> list[Share]:
    return [
        Share(place, len(allocation), sum(allocation[:place]), users, sum(allocation))
        for place, users in enumerate(allocation)
    ]


def _body(file: Path) -> list[str]:
    head, *rows = file.read_text().splitlines()
    assert head == "username,password"
    return rows


@pytest.mark.parametrize(("rows", "allocation"), [(10, [4, 3, 3]), (3, [1, 1, 1]), (7, [5])])
def test_partitioned_rows_are_all_there_and_none_is_there_twice(
    tmp_path: Path, rows: int, allocation: list[int]
) -> None:
    had = []
    for share in _shares(allocation):
        root = tmp_path / str(share.ordinal)
        file = _file(root, _accounts(rows))
        share_out(
            SharedOut(path=PATH, distribution=Distribution.PARTITIONED),
            [_reads()], root, root, share,
        )  # fmt: skip
        had.append(_body(file))
    assert sorted(sum(had, [])) == sorted(_accounts(rows).splitlines()[1:])  # noqa: RUF017
    assert max(map(len, had)) - min(map(len, had)) <= 1


@pytest.mark.parametrize(("rows", "allocation"), [(20, [3, 3, 2]), (8, [3, 3, 2])])
def test_unique_rows_belong_to_one_user_each(
    tmp_path: Path, rows: int, allocation: list[int]
) -> None:
    whose: dict[str, tuple[int, int]] = {}
    each = []
    for share in _shares(allocation):
        root = tmp_path / str(share.ordinal)
        file = _file(root, _accounts(rows))
        share_out(
            SharedOut(path=PATH, distribution=Distribution.UNIQUE), [_reads()], root, root, share
        )
        # Anything else that reads all of it finds nothing, and says so.
        assert not file.exists()
        for user in range(1, share.users + 1):
            own = _body(root / data.own_file(PATH, user))
            each.append(len(own))
            for row in own:
                assert whose.setdefault(row, (share.ordinal, user)) == (share.ordinal, user)
    assert len(whose) == rows
    assert min(each) >= 1 and max(each) - min(each) <= 1


@pytest.mark.parametrize(
    ("text", "how", "rows"),
    [
        ("username,password\na,1\nb,2\n", {}, 2),
        # No names in the plan: the first line has them.
        ("username,password\na,1\nb,2", {"names": (), "ignores_first_line": False}, 2),
        ("a,1\nb,2\n", {"ignores_first_line": False}, 2),
        # An empty line would be the end of the file to JMeter.
        ("username,password\r\na,1\r\n\r\nb,2\r\n\r\n", {}, 2),
        ("username,password\ra,1\rb,2\r", {}, 2),
        # A value with a line break in it, where the plan allows one.
        ('username,password\n"a\nb",1\nc,2\n', {"quoted": True}, 2),
        ('username,password\n"a\nb",1\nc,2\n', {}, 3),
    ],
)
def test_rows_are_counted_as_the_plan_reads_them(
    tmp_path: Path, text: str, how: dict[str, object], rows: int
) -> None:
    _file(tmp_path, text)
    wanted = SharedOut(path="./data/users.csv", distribution=Distribution.UNIQUE)
    assert check(wanted, [_reads(**how)], tmp_path, tmp_path) == rows


@pytest.mark.parametrize(
    ("way", "text", "how", "said"),
    [
        ("unique", _accounts(5), {}, "it has 5 rows for 6 virtual users"),
        ("partitioned", _accounts(2), {}, "it has 2 rows for 3 generators"),
        ("unique", _accounts(8) + "user3,s3\n", {}, "rows 4 and 9 are the same"),
        ("unique", _accounts(8), {"ignores_first_line": False}, 'Tick "Ignore first line"'),
        ("unique", "", {}, "it is empty"),
        ("unique", _accounts(8) + '"x\n', {"quoted": True}, "never closed"),
        ("unique", _accounts(8), {"encoding": "UTF-16"}, "use UTF-8"),
        ("unique", _accounts(8), {"recycles": False}, 'goes on with "<EOF>"'),
        ("partitioned", _accounts(8), {"share_mode": "shareMode.thread"}, "from the beginning"),
        ("partitioned", _accounts(8), {"share_mode": "k${__threadNum}"}, "from the beginning"),
        ("unique", _accounts(8), {"filename": "data/others.csv"}, "no CSV Data Set"),
        ("unique", _accounts(8), {"filename": "${DIR}/users.csv"}, "no CSV Data Set"),
    ],
)
def test_what_cannot_be_kept_is_refused(
    tmp_path: Path, way: str, text: str, how: dict[str, object], said: str
) -> None:
    _file(tmp_path, text)
    wanted = SharedOut(path=PATH, distribution=Distribution(way))
    with pytest.raises(DataProblem, match=said):
        check(wanted, [_reads(**how)], tmp_path, tmp_path, users=6, generators=3)


def test_one_file_read_in_two_ways_is_refused(tmp_path: Path) -> None:
    _file(tmp_path, _accounts(8))
    ways = [_reads(), _reads(names=())]
    assert check(SharedOut(path=PATH, distribution=Distribution.UNIQUE), ways, tmp_path, tmp_path)
    ways.append(_reads(ignores_first_line=False))
    with pytest.raises(DataProblem, match="two different ways"):
        check(SharedOut(path=PATH, distribution=Distribution.UNIQUE), ways, tmp_path, tmp_path)


def test_a_file_outside_the_plans_directory_is_not_touched(tmp_path: Path) -> None:
    plans = tmp_path / "repo" / "perf"
    plans.mkdir(parents=True)
    outside = tmp_path / "secret.csv"
    outside.write_text(_accounts(8))
    (plans / "link.csv").symlink_to(outside)
    for path in ("../../secret.csv", "link.csv", str(outside)):
        wanted = SharedOut(path=path, distribution=Distribution.UNIQUE)
        with pytest.raises(DataProblem, match="outside the directory"):
            check(wanted, [_reads(filename=path)], plans, tmp_path / "repo")
    assert outside.read_text() == _accounts(8)


def test_a_plan_says_how_it_reads_its_files() -> None:
    text = (
        '<jmeterTestPlan><hashTree><CSVDataSet testclass="CSVDataSet">'
        '<stringProp name="filename">data/users.csv</stringProp>'
        '<stringProp name="variableNames">a, b</stringProp>'
        '<boolProp name="stopThread">true</boolProp>'
        '<boolProp name="quotedData">true</boolProp></CSVDataSet><hashTree/>'
        '<KIND testclass="KIND" testname="U"><stringProp name="n">${__P(threads)}</stringProp>'
        "</KIND><hashTree/>"
        '<X name="${__CSVRead(data/ids.csv,0)}"/></hashTree></jmeterTestPlan>'
    )
    summary = parse_plan(text.replace("KIND", "ThreadGroup"))
    [data_set] = summary.data_sets
    assert data_set == DataSet(filename="data/users.csv", names=("a", "b"), quoted=True, stops=True)
    assert not data_set.runs_out
    assert summary.read_by_functions == ["data/ids.csv"]
    assert summary.numbered_users
    # It starts users as it goes, with numbers past what was asked for.
    assert not parse_plan(text.replace("KIND", "OpenModelThreadGroup")).numbered_users

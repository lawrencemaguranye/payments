from pathlib import Path

import pytest

from parse_postilion_log import (
    AMBIGUOUS,
    PLAIN,
    REAL,
    SYNTHETIC,
    analyse,
    correlate,
    parse_log,
    parse_timestamp,
)

FIXTURE = Path(__file__).parent / "fixtures" / "authsdk_signature_drift.log"


@pytest.fixture
def triaged():
    entries, preamble = parse_log(FIXTURE.read_text(), year=2026)
    correlate(entries)
    return entries, preamble, analyse(entries)


def test_parses_every_entry(triaged):
    entries, preamble, _ = triaged
    assert len(entries) == 5
    assert preamble == 0


def test_timestamp_uses_postilion_hour_separator():
    parsed = parse_timestamp("Aug 18 14h55:49.921", year=2026)
    assert (parsed.hour, parsed.minute, parsed.second) == (14, 55, 49)
    assert parsed.microsecond == 921000


def test_debug_output_traces_are_not_treated_as_failures(triaged):
    """A bare java.lang.Exception raised by debugOutput never failed."""
    entries, _, _ = triaged
    kinds = [entry.kind for entry in entries]
    assert kinds.count(SYNTHETIC) == 2
    assert kinds.count(REAL) == 1
    assert kinds.count(AMBIGUOUS) == 0
    assert kinds.count(PLAIN) == 2


def test_real_exception_keeps_type_and_message(triaged):
    entries, _, _ = triaged
    failure = next(entry for entry in entries if entry.kind == REAL)
    assert failure.trace.type == "com.microsoft.sqlserver.jdbc.SQLServerException"
    assert "too many arguments specified" in failure.trace.message
    assert failure.event == 3


def test_business_frame_skips_jdbc_and_proxy_plumbing(triaged):
    entries, _, _ = triaged
    failure = next(entry for entry in entries if entry.kind == REAL)
    assert failure.trace.business_frame.cls.endswith("ServiceProviderPostCard")
    assert failure.trace.business_frame.method == "retrieveCardAndAccountWithBalances"


def test_bind_parameters_are_counted_from_the_call_syntax(triaged):
    entries, _, _ = triaged
    procs = {entry.proc: entry.bind_count for entry in entries if entry.proc}
    assert procs == {"otp_get_crd_and_acc_w_bal": 10, "otp_get_crd_details_1": 8}


def test_unkeyed_entries_correlate_to_the_surrounding_transaction(triaged):
    entries, _, _ = triaged
    failure = next(entry for entry in entries if entry.kind == REAL)
    assert failure.switch_key_absent is False
    assert failure.group == "000000123456"
    assert failure.correlation == "inferred"


def test_correlation_window_is_respected():
    entries, _ = parse_log(FIXTURE.read_text(), year=2026)
    correlate(entries, window_ms=1)
    unkeyed = [entry for entry in entries if entry.correlation == "orphan"]
    assert unkeyed, "a 1ms window should leave entries unattributable"


def test_signature_drift_is_reported_as_critical(triaged):
    _, _, findings = triaged
    drift = [f for f in findings if f.title.startswith("Stored-procedure signature drift")]
    assert len(drift) == 1
    assert drift[0].severity == "critical"
    assert "otp_get_crd_details_1" in drift[0].title
    # The bind count from the debug line is carried into the evidence.
    assert any("bound 8 parameter(s)" in item for item in drift[0].evidence)


def test_clean_log_produces_no_findings():
    entries, _ = parse_log(
        "[Aug 18 14h55:49.918] - [TRANMGR] Transaction approved (switch key: 000000123456)\n",
        year=2026,
    )
    correlate(entries)
    assert analyse(entries) == []

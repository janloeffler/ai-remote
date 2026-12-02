from agent import main, state


def _setup(tmp_path, monkeypatch, count, fail_on_batch=None):
    sessions = [{"id": f"claude-code:s{i:03d}", "last_updated_at": "t1"} for i in range(count)]
    monkeypatch.setattr("agent.claude_code_source.list_claude_code_sessions", lambda: sessions)
    monkeypatch.setattr("agent.cursor_source.list_cursor_sessions", lambda: [])
    monkeypatch.setattr("agent.cursor_source.enrich_with_messages", lambda s: None)
    pushes = []

    def fake_push_sync(base_url, api_key, batch, client, **kw):
        pushes.append([s["id"] for s in batch])
        return fail_on_batch is None or len(pushes) != fail_on_batch

    jobs_polled = []
    monkeypatch.setattr("agent.uploader.push_sync", fake_push_sync)
    monkeypatch.setattr(
        "agent.jobs.fetch_pending_jobs",
        lambda *a: jobs_polled.append(True) or {"jobs": [], "poll_interval_seconds": 60},
    )
    config = main.Config(backend_url="http://b", api_key="k", state_path=tmp_path / "sync_state.json")
    return config, pushes, jobs_polled


def test_full_resync_is_split_into_batches_and_capped_per_cycle(tmp_path, monkeypatch):
    config, pushes, jobs_polled = _setup(tmp_path, monkeypatch, count=130)
    main.run_cycle(config, client=None)
    assert [len(p) for p in pushes] == [20] * 5
    assert len(state.load_synced_ids(config.state_path)) == 100
    assert jobs_polled  # jobs are still served during a long resync

    pushes.clear()
    main.run_cycle(config, client=None)
    assert [len(p) for p in pushes] == [20, 10]
    assert len(state.load_synced_ids(config.state_path)) == 130


def test_a_rejected_batch_does_not_block_the_batches_after_it(tmp_path, monkeypatch):
    config, pushes, jobs_polled = _setup(tmp_path, monkeypatch, count=60, fail_on_batch=2)
    main.run_cycle(config, client=None)
    assert len(pushes) == 3
    synced = state.load_synced_ids(config.state_path)
    assert set(synced) == set(pushes[0]) | set(pushes[2])
    assert jobs_polled


def test_two_failed_batches_in_a_row_stop_the_push(tmp_path, monkeypatch):
    config, pushes, jobs_polled = _setup(tmp_path, monkeypatch, count=100, fail_on_batch=None)
    monkeypatch.setattr("agent.uploader.push_sync", lambda *a, **kw: pushes.append(1) or False)
    main.run_cycle(config, client=None)
    assert len(pushes) == 2
    assert state.load_synced_ids(config.state_path) == {}
    assert jobs_polled


def test_cursor_sessions_are_enriched_per_batch_only(tmp_path, monkeypatch):
    cursor = [{"id": f"cursor:c{i:03d}", "last_updated_at": "t1"} for i in range(150)]
    monkeypatch.setattr("agent.claude_code_source.list_claude_code_sessions", lambda: [])
    monkeypatch.setattr("agent.cursor_source.list_cursor_sessions", lambda: cursor)
    enriched = []
    monkeypatch.setattr("agent.cursor_source.enrich_with_messages", lambda s: enriched.extend(x["id"] for x in s))
    monkeypatch.setattr("agent.uploader.push_sync", lambda *a, **kw: True)
    monkeypatch.setattr("agent.jobs.fetch_pending_jobs", lambda *a: {"jobs": [], "poll_interval_seconds": 60})
    config = main.Config(backend_url="http://b", api_key="k", state_path=tmp_path / "sync_state.json")
    main.run_cycle(config, client=None)
    assert len(enriched) == 100  # only the sessions pushed this cycle, not all 150


def test_newest_sessions_are_pushed_first(tmp_path, monkeypatch):
    old = [{"id": f"cursor:old{i:03d}", "last_updated_at": f"2026-01-01T00:00:{i % 60:02d}+00:00"} for i in range(150)]
    newest = {"id": "claude-code:new", "last_updated_at": "2026-12-02T07:40:53.819Z"}
    monkeypatch.setattr("agent.claude_code_source.list_claude_code_sessions", lambda: [newest])
    monkeypatch.setattr("agent.cursor_source.list_cursor_sessions", lambda: old)
    monkeypatch.setattr("agent.cursor_source.enrich_with_messages", lambda s: None)
    pushed = []
    monkeypatch.setattr("agent.uploader.push_sync", lambda url, key, batch, **kw: pushed.append([s["id"] for s in batch]) or True)
    monkeypatch.setattr("agent.jobs.fetch_pending_jobs", lambda *a: {"jobs": [], "poll_interval_seconds": 60})
    config = main.Config(backend_url="http://b", api_key="k", state_path=tmp_path / "sync_state.json")
    main.run_cycle(config, client=None)
    assert pushed[0][0] == "claude-code:new"

"""GET /plugins/ui: the generic add-on list. It is not part of /status."""


def _board(mk_client):
    c = mk_client(telemetry_start=False)
    c.app.state.ctx.ui_extensions.clear()
    return c


def test_plugins_ui_is_empty_without_extensions(mk_client):
    c = _board(mk_client)
    assert c.get("/plugins/ui").json() == {"extensions": []}


def test_a_same_origin_script_is_listed(mk_client):
    c = _board(mk_client)
    c.app.state.ctx.ui_extensions.append({
        "id": "foo",
        "label": "Foo",
        "script": "/plugins/foo/widget.js",
        "default_enabled": True,
    })
    assert c.get("/plugins/ui").json() == {"extensions": [{
        "id": "foo",
        "label": "Foo",
        "script": "/plugins/foo/widget.js",
        "default_enabled": True,
    }]}


def test_external_and_escaping_scripts_are_dropped(mk_client):
    c = _board(mk_client)
    c.app.state.ctx.ui_extensions.extend([
        {"id": "evil", "script": "https://evil.example/x.js"},
        {"id": "js", "script": "javascript:alert(1)"},
        {"id": "dot", "script": "../escape"},
        {"id": "climb", "script": "/plugins/../secret.js"},
        {"id": "ok", "label": "Ok", "script": "/plugins/foo/widget.js", "default_enabled": False},
        "nope",
        {"id": "", "script": "/plugins/x.js"},
        {"script": "/plugins/x.js"},
    ])
    assert c.get("/plugins/ui").json() == {"extensions": [{
        "id": "ok",
        "label": "Ok",
        "script": "/plugins/foo/widget.js",
        "default_enabled": False,
    }]}


def test_a_missing_default_counts_as_on_and_a_missing_label_is_the_id(mk_client):
    c = _board(mk_client)
    c.app.state.ctx.ui_extensions.append({"id": "foo", "script": "/plugins/foo/widget.js"})
    assert c.get("/plugins/ui").json()["extensions"] == [{
        "id": "foo",
        "label": "foo",
        "script": "/plugins/foo/widget.js",
        "default_enabled": True,
    }]

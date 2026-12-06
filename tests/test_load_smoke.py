from director.evaluation.load_smoke import run


async def test_offline_smoke():
    result = await run(4, 2)
    assert result["mode"] == "offline_fake"
    assert result["statuses"] == {201: 4}

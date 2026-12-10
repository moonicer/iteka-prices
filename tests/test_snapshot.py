from iteka.snapshot import last_page


def test_last_page_finds_max():
    html = '<a href="?GlossaryTnfull_page=2">2</a> <a href="?GlossaryTnfull_page=7">7</a>'
    assert last_page(html) == 7


def test_last_page_defaults_to_1_without_pagination():
    assert last_page("<html>no pager here</html>") == 1
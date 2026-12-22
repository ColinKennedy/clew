# Guided QML transitions

A guided step that opens a panel should play the same transition as opening
that panel by hand. The reported starting behavior is an immediate panel
change. Verify the host path and distinguish existing row scrolling from panel
visibility. Success means visible animation with host defaults, immediate
guided changes when requested, and unchanged timing for direct and A2UI changes.

The starting code used immediate native dock changes. QML already animated
row reveals. The host now starts a QML fade on workflow panel show and
expand, using the same dock events for manual and guided actions. The chat
launch flag scopes instant mode to guided operations on either driver.
ClewKit's public API stays host-independent.

The first regression run stopped at test setup because the synthetic step
used a string where the driver expects a WidgetChangeKind. The corrected
test exercises the real in-process driver and waits for the QML animation
to finish. Test with `uv run pytest tests/test_guided_animation.py` from
host. Native dock hide and collapse have no QML exit transition. Adding
one would require keeping the surface visually present during a logical dock
change, including placement and pin checks during that interval.

The first MCP regression stopped in fixture setup because the server requires
an explicit host argument. With the fixture corrected, the five animation
cases, MCP server tests and scenario player scroll tests passed together
(20 tests). The direct-driver cases observed intermediate QML opacity and
final opacity. The HTTP MCP case checked that a per-call override reaches QML
and the next default call animates. The ClewKit documentation suite passed
all 28 tests.

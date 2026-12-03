from django.template.loader import render_to_string


def test_lesson_objectives_show_four_item_preview_and_expand_the_remainder():
    objectives = [f"Objective {number}" for number in range(1, 11)]

    html = render_to_string("learning/_lesson_objective_list.html", {"objectives": objectives})

    preview = html.split('cd-objective-list cd-objective-preview"', 1)[1].split("</ul>", 1)[0]
    remainder = html.split('cd-objective-list cd-objective-more"', 1)[1]
    assert preview.count('class="cd-objective"') == 4
    assert remainder.count('class="cd-objective"') == 6
    assert "View all 10 learning objectives" in html


def test_lesson_objectives_do_not_show_accordion_for_four_items():
    html = render_to_string(
        "learning/_lesson_objective_list.html",
        {"objectives": [f"Objective {number}" for number in range(1, 5)]},
    )

    assert html.count('class="cd-objective"') == 4
    assert "cd-objective-details" not in html

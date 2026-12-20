from services.smart_model_router import SmartModelRouter, TaskType


def test_dice_and_combat_follow_the_table_language():
    for t in (TaskType.DICE_ROLLING, TaskType.COMBAT):
        assert SmartModelRouter.resolve_role(t, {"reply_language": "el"}) == "storyteller_el"
        assert SmartModelRouter.resolve_role(t, {"reply_language": "en"}) == "storyteller_en"
        assert SmartModelRouter.resolve_role(t, {}) == "storyteller_en"


def test_explicit_roles_win():
    assert SmartModelRouter.resolve_role(TaskType.DICE_ROLLING, {"ai_role": "utility"}) == "utility"
    assert SmartModelRouter.resolve_role(TaskType.DICE_ROLLING, {"ai_role": "storyteller", "reply_language": "el"}) == "storyteller_el"


def test_other_tasks_follow_the_table_language_too():
    assert SmartModelRouter.resolve_role(TaskType.GENERAL, {"reply_language": "el"}) == "storyteller_el"
    assert SmartModelRouter.resolve_role(TaskType.GENERAL, {"reply_language": "en"}) == "storyteller_en"

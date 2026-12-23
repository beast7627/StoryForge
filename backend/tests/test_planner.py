import pytest
from app.production.planner import parse_plan

def test_valid_production_plan_is_structured():
    plan=parse_plan('''```json
    {"chapters":[{"title":"One","summary":"Opening","scenes":[{"title":"Arrival","description":"Mara arrives","location":"Tower","estimated_duration_seconds":20,"shots":[{"description":"Wide arrival","visual_prompt":"cinematic tower","duration_seconds":5}]}]}]}
    ```''')
    assert plan.chapters[0].scenes[0].shots[0].duration_seconds==5

def test_invalid_plan_is_rejected_before_persistence():
    with pytest.raises(ValueError,match="Invalid production plan"):parse_plan('{"chapters":[{"title":"Empty","scenes":[]}]}')

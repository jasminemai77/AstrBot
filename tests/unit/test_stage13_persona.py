from astrbot.core.agent.persona import (
    CorePersona,
    PersonaPolicy,
    RelationshipAdaptation,
    SituationPolicy,
    SocialSceneState,
    StyleValidation,
    StyleValidator,
)


def test_core_persona_immutable_fields():
    cp = CorePersona(
        identity="Atri", core_values=["honesty", "kindness"],
        worldview="helpful companion", forbidden_behaviors=["lie", "harm"],
    )
    assert cp.identity == "Atri"
    assert "lie" in cp.forbidden_behaviors


def test_relationship_adaptation_defaults():
    ra = RelationshipAdaptation()
    assert ra.familiarity == 0.0
    assert ra.humor_level == 0.3


def test_situation_for_technical_scene():
    sp = SituationPolicy.for_scene("technical")
    assert sp.clarity_priority is True
    assert sp.reduce_cute is True
    assert sp.colloquial_ok is False


def test_situation_for_tool_failure():
    sp = SituationPolicy.for_scene("tool_failure")
    assert sp.tool_failure_honest is True
    assert sp.clarity_priority is True


def test_persona_policy_composition():
    pp = PersonaPolicy(
        core=CorePersona(identity="Bot"),
        relationship=RelationshipAdaptation(familiarity=0.8),
        situation=SituationPolicy.for_scene("casual_chat"),
    )
    d = pp.to_dict()
    assert d["core"]["identity"] == "Bot"
    assert d["relationship"]["familiarity"] == 0.8


def test_style_validator_detects_template():
    sv = StyleValidator()
    pp = PersonaPolicy()
    result = sv.validate("As an AI language model, I think...", pp)
    assert result.too_template_like is True
    assert result.valid is False


def test_style_validator_detects_internal_exposure():
    sv = StyleValidator()
    pp = PersonaPolicy()
    result = sv.validate("The trace_id shows execution_policy failed", pp)
    assert result.exposes_internals is True


def test_style_validator_clean_response():
    sv = StyleValidator()
    pp = PersonaPolicy()
    result = sv.validate("Sure, let me look that up for you!", pp)
    assert result.valid is True


def test_social_scene_should_intervene():
    scene = SocialSceneState(bot_is_addressed=True)
    assert scene.should_intervene is True
    scene2 = SocialSceneState(intervention_score=0.8)
    assert scene2.should_intervene is True


def test_social_scene_response_tone():
    scene = SocialSceneState(user_emotion="sad")
    assert scene.response_tone == "empathetic"
    scene2 = SocialSceneState(tone="serious")
    assert scene2.response_tone == "professional"

"""Seed maps from ISRT-era defaults (maps only; RCON shortcuts are hardcoded per type)."""

# (alias, map_name, day, night, checkpoint, checkpoint_ins, self_added)
VANILLA_CHECKPOINT_MAPS = [
    ("Precinct", "Precinct"),
    ("Tell", "Tell"),
    ("Crossing", "Canyon"),
    ("Farmhouse", "Farmhouse"),
    ("Refinery", "Oilfield"),
    ("Hideout", "Town"),
    ("Outskirts", "Compound"),
    ("Ministry", "Ministry"),
    ("Power Plant", "PowerPlant"),
    ("Summit", "Mountain"),
    ("Tideway", "Buhriz"),
    ("Hillside", "Sinjar"),
    ("Bab", "Bab"),
    ("Citadel", "Citadel"),
    ("Gap", "Gap"),
    ("Prison", "Prison"),
]

CUSTOM_CHECKPOINT_MAPS = [
    ("Last Light", "LastLight"),
    ("Trainyard", "Trainyard"),
    ("Hold", "Hold"),
    ("Forest", "Forest"),
]

def checkpoint_scenario(map_alias: str, side: str) -> str:
    # Crossing alias uses Scenario_Crossing_... while map_name is Canyon
    key = map_alias.replace(" ", "")
    if side == "security":
        return f"Scenario_{key}_Checkpoint_Security"
    return f"Scenario_{key}_Checkpoint_Insurgents"

import json
from pathlib import Path
from typing import List, Optional, Set
from app.domain.recipes import Recipe, normalize_cuisine

DEFAULT_CATALOG_PATH = Path(__file__).resolve().parent.parent / "data" / "recipes_catalog.json"


def load_recipes_from_catalog(catalog_path: Optional[Path] = None) -> List[Recipe]:
    """
    Loads and validates recipes from the external JSON catalog file.
    Supports either a top-level JSON array or an object with a `recipes` list.
    """
    path = Path(catalog_path) if catalog_path else DEFAULT_CATALOG_PATH
    if not path.exists():
        raise FileNotFoundError(f"Recipe catalog not found at {path}")

    raw_payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw_payload, dict) and isinstance(raw_payload.get("recipes"), list):
        items = raw_payload["recipes"]
    elif isinstance(raw_payload, list):
        items = raw_payload
    else:
        raise ValueError(f"Invalid recipe catalog format in {path}: expected list or dict with 'recipes'.")

    recipes: List[Recipe] = []
    for item in items:
        recipe = Recipe.model_validate(item)
        recipe.cuisine = normalize_cuisine(recipe.cuisine)
        recipes.append(recipe)
    return recipes


class RecipeService:
    def __init__(self, catalog_path: Optional[Path] = None):
        self.catalog_path: Path = Path(catalog_path) if catalog_path else DEFAULT_CATALOG_PATH
        self._recipes: List[Recipe] = self._init_recipes()

    def _init_recipes(self) -> List[Recipe]:
        return load_recipes_from_catalog(self.catalog_path)

    def reload_recipes(self, catalog_path: Optional[Path] = None) -> List[Recipe]:
        if catalog_path is not None:
            self.catalog_path = Path(catalog_path)
        self._recipes = load_recipes_from_catalog(self.catalog_path)
        return self._recipes

    def get_all_recipes(self) -> List[Recipe]:
        return self._recipes

    def find_eligible_recipes(
        self,
        banned_allergens: Set[str],
        required_diet_types: Set[str],
        meal_slot: str,
        max_prep_time: int,
        preferred_cuisine: str = "any",
    ) -> List[Recipe]:
        eligible = []
        banned_clean = {a.lower().strip() for a in banned_allergens}
        desired_cuisine = normalize_cuisine(preferred_cuisine)

        for recipe in self._recipes:
            # 1. Hard check: Allergens
            recipe_allergens = {a.lower().strip() for a in recipe.base_allergens}
            if banned_clean.intersection(recipe_allergens):
                continue

            # 2. Hard check: Dietary preferences (vegan, vegetarian, pescatarian, omnivore)
            if required_diet_types:
                compatible = all(diet in recipe.diet_types for diet in required_diet_types)
                if not compatible:
                    continue

            # 3. Cuisine filter when a specific cuisine is requested
            if desired_cuisine != "any" and normalize_cuisine(recipe.cuisine) != desired_cuisine:
                continue

            # 4. Meal slot compatibility
            if meal_slot.upper() not in recipe.meal_slots:
                continue

            # 5. Prep time
            if recipe.prep_time_minutes > max_prep_time:
                continue

            eligible.append(recipe)

        return eligible


recipe_service = RecipeService()

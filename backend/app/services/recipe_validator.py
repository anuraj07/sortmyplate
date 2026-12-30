import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple, Union
from pydantic import BaseModel, Field, ValidationError
from app.domain.recipes import Recipe, SUPPORTED_CUISINES, normalize_cuisine

VALID_MEAL_SLOTS: Set[str] = {"BREAKFAST", "LUNCH", "DINNER", "SNACK"}
VALID_DIET_TYPES: Set[str] = {"omnivore", "vegetarian", "vegan", "pescatarian"}
CORE_FINISH_BIOMARKERS: Set[str] = {"FERRITIN", "APOB", "HBA1C", "HS_CRP"}

# Thresholds aligned with ConsensusEngine.score_recipe_for_group()
LOW_SAT_FAT_MAX_G = 4.0
LOW_GLYCEMIC_MAX = 10.0
HIGH_SOLUBLE_FIBER_MIN_G = 8.0

_SAFE_COMPOUND_MASKS: Tuple[re.Pattern, ...] = (
    re.compile(r"\b(dairy|milk|gluten|wheat|soy|peanut|tree[- ]?nut|nut|egg|fish|shellfish|sesame)[- ]free\b", re.IGNORECASE),
    re.compile(r"\b(coconut|oat|rice|hemp|flax|soy|soya|almond|cashew|plant)[- ]+milk\b", re.IGNORECASE),
    re.compile(r"\bcoconut\s+cream\b", re.IGNORECASE),
    re.compile(r"\b(sunflower|pumpkin|seed|peanut|almond|cashew|cocoa|shea|apple|nut)\s+(?:seed\s+)?butter\b", re.IGNORECASE),
    re.compile(r"\bwater\s+chestnuts?\b", re.IGNORECASE),
    re.compile(r"\bbuckwheat\b", re.IGNORECASE),
    re.compile(r"\beggplants?\b", re.IGNORECASE),
)

_ALLERGEN_ALIASES: Dict[str, str] = {
    "milk": "dairy",
    "lactose": "dairy",
    "wheat": "gluten",
    "peanut": "peanuts",
    "tree_nuts": "tree nuts",
    "tree_nut": "tree nuts",
    "treenut": "tree nuts",
    "treenuts": "tree nuts",
    "nuts": "tree nuts",
    "eggs": "egg",
    "soya": "soy",
}

_ALLERGEN_PATTERNS: Dict[str, re.Pattern] = {
    "dairy": re.compile(
        r"\b(milk|cheese|paneer|yogurt|yoghurt|ghee|butter|buttermilk|cream|whey|casein|lactose|"
        r"kefir|curd|ricotta|mozzarella|parmesan|feta|cheddar|halloumi|labneh|mascarpone|dahi|malai|khoya)\b",
        re.IGNORECASE,
    ),
    "gluten": re.compile(
        r"\b(wheat|barley|rye|spelt|kamut|farro|semolina|couscous|seitan|malt|soy sauce|shoyu|"
        r"udon|ramen|pita|naan|roti|chapati|paratha|all[- ]purpose flour|wheat flour|maida|atta|bulgur|triticale|orzo)\b",
        re.IGNORECASE,
    ),
    "peanuts": re.compile(r"\b(peanuts?|groundnuts?)\b", re.IGNORECASE),
    "tree nuts": re.compile(
        r"\b(almonds?|cashews?|walnuts?|pecans?|pistachios?|hazelnuts?|macadamias?|"
        r"brazil nuts?|pine nuts?|chestnuts?|filberts?)\b",
        re.IGNORECASE,
    ),
    "soy": re.compile(r"\b(soy|soya|soybeans?|tofu|edamame|tempeh|miso|tamari)\b", re.IGNORECASE),
    "shellfish": re.compile(
        r"\b(shrimp|prawns?|crab|lobster|clams?|mussels?|oysters?|scallops?|crawfish|crayfish|"
        r"squid|calamari|octopus|langoustine)\b",
        re.IGNORECASE,
    ),
    "fish": re.compile(
        r"\b(fish|salmon|tuna|cod|mackerel|sardines?|anchovies|anchovy|trout|halibut|tilapia|"
        r"snapper|sea bass|herring|haddock|mahi|catfish|pollock|branzino|bonito)\b",
        re.IGNORECASE,
    ),
    "egg": re.compile(r"\b(eggs?|egg whites?|egg yolks?|mayonnaise|mayo|meringue|frittata|omelette)\b", re.IGNORECASE),
    "sesame": re.compile(r"\b(sesame|tahini|gingelly|benne)\b", re.IGNORECASE),
}

_MEAT_POULTRY_PATTERN = re.compile(
    r"\b(chicken|beef|pork|lamb|mutton|turkey|duck|bacon|ham|sausage|prosciutto|venison|veal|"
    r"steak|gelatin|lard|tallow|bone broth|chorizo|pepperoni|meat|poultry)\b",
    re.IGNORECASE,
)

_SEAFOOD_PATTERN = re.compile(
    r"\b(fish|salmon|tuna|cod|mackerel|sardines?|anchovies|anchovy|trout|halibut|tilapia|"
    r"snapper|sea bass|herring|haddock|mahi|catfish|pollock|branzino|bonito|"
    r"shrimp|prawns?|crab|lobster|clams?|mussels?|oysters?|scallops?|crawfish|crayfish|"
    r"squid|calamari|octopus|langoustine|fish sauce|oyster sauce)\b",
    re.IGNORECASE,
)

_BEE_AND_ANIMAL_BYPRODUCT_PATTERN = re.compile(
    r"\b(honey|bee pollen|beeswax|royal jelly)\b",
    re.IGNORECASE,
)

_HIGH_PURINE_PATTERN = re.compile(
    r"\b(anchovies|anchovy|sardines?|mackerel|herring|mussels?|scallops?|liver|kidney(?!\s+beans?)|"
    r"organ meat|sweetbread|yeast extract|salmon|tuna|shrimp|prawns?|crab|lobster|"
    r"beef|pork|lamb|mutton|venison|duck|chicken|turkey|meat)\b",
    re.IGNORECASE,
)


class ValidationResult(BaseModel):
    valid: bool
    recipe: Optional[Recipe] = None
    errors: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


def normalize_allergen_name(raw: str) -> str:
    cleaned = raw.strip().lower().replace("_", " ")
    return _ALLERGEN_ALIASES.get(cleaned, cleaned)


def _sanitize_text_for_allergen_scan(text: str) -> str:
    """
    Neutralize known safe food compound words (e.g., coconut milk, eggplant,
    buckwheat, sunflower seed butter) without stripping true allergens like
    soy in soy milk or almond in almond butter.
    """
    cleaned = text
    # Mask "-free" claims first
    cleaned = _SAFE_COMPOUND_MASKS[0].sub(" ", cleaned)
    # Mask plant milks while preserving the plant source token (soy/almond/cashew)
    cleaned = re.sub(
        r"\b(coconut|oat|rice|hemp|flax|soy|soya|almond|cashew|plant)[- ]+milk\b",
        r"\1 beverage",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\bcoconut\s+cream\b", "coconut liquid", cleaned, flags=re.IGNORECASE)
    # Mask seed/nut butters while preserving the nut/peanut token
    cleaned = re.sub(
        r"\b(sunflower|pumpkin|seed|peanut|almond|cashew|cocoa|shea|apple|nut)\s+(?:seed\s+)?butter\b",
        r"\1 spread",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\bwater\s+chestnuts?\b", "water root", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:king[- ]+)?oyster\s+mushrooms?\b", "pleurotus mushroom", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\blobster\s+mushrooms?\b", "hypomyces mushroom", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bcream\s+of\s+tartar\b", "tartaric acid", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bbuckwheat\b", "pseudocereal", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\beggplants?\b", "aubergine", cleaned, flags=re.IGNORECASE)
    return cleaned


def detect_allergens_in_text(text: str) -> Set[str]:
    """Scan ingredient text for canonical allergen categories."""
    sanitized = _sanitize_text_for_allergen_scan(text)
    found: Set[str] = set()
    for allergen, pattern in _ALLERGEN_PATTERNS.items():
        if pattern.search(sanitized):
            found.add(allergen)
    return found


def _ingredient_scan_blob(name: str, unit: str, tags: Iterable[str]) -> str:
    return " ".join([name, unit, *(tags or ())]).strip()


def validate_recipe(
    raw_recipe: Union[Recipe, Dict[str, Any]],
    existing_recipes: Optional[Sequence[Recipe]] = None,
    *,
    strict_flags: bool = True,
    require_core_finishes: bool = True,
) -> ValidationResult:
    """
    Deterministic verification gate for Gemini-generated or catalog recipes.
    Checks schema validity, uniqueness, allergen & diet contradictions,
    macro/calorie sanity, clinical flag thresholds, and core custom finishes.
    """
    errors: List[str] = []
    warnings: List[str] = []

    if isinstance(raw_recipe, Recipe):
        recipe = raw_recipe.model_copy(deep=True)
    else:
        try:
            recipe = Recipe.model_validate(raw_recipe)
        except ValidationError as exc:
            return ValidationResult(
                valid=False,
                errors=[f"Pydantic schema validation failed: {err['loc']} - {err['msg']}" for err in exc.errors()],
            )

    # 1. Normalize & validate core metadata
    recipe.id = recipe.id.strip()
    recipe.title = " ".join(recipe.title.split())
    recipe.description = recipe.description.strip()
    recipe.cuisine = normalize_cuisine(recipe.cuisine)
    recipe.meal_slots = [s.strip().upper() for s in recipe.meal_slots if s and s.strip()]
    recipe.diet_types = [d.strip().lower() for d in recipe.diet_types if d and d.strip()]
    recipe.base_allergens = sorted({normalize_allergen_name(a) for a in recipe.base_allergens if a and a.strip()})

    if not recipe.id:
        errors.append("Recipe id must be non-empty.")
    if not recipe.title:
        errors.append("Recipe title must be non-empty.")
    if not recipe.description:
        errors.append("Recipe description must be non-empty.")
    if recipe.cuisine == "any" or recipe.cuisine not in SUPPORTED_CUISINES:
        errors.append(
            f"Invalid cuisine '{recipe.cuisine}'. Must be one of {sorted(c for c in SUPPORTED_CUISINES if c != 'any')}."
        )
    if not recipe.meal_slots:
        errors.append("meal_slots must contain at least one meal slot.")
    else:
        invalid_slots = [s for s in recipe.meal_slots if s not in VALID_MEAL_SLOTS]
        if invalid_slots:
            errors.append(f"Invalid meal_slots: {invalid_slots}. Allowed: {sorted(VALID_MEAL_SLOTS)}.")

    if not recipe.diet_types:
        errors.append("diet_types must contain at least one diet type.")
    else:
        invalid_diets = [d for d in recipe.diet_types if d not in VALID_DIET_TYPES]
        if invalid_diets:
            errors.append(f"Invalid diet_types: {invalid_diets}. Allowed: {sorted(VALID_DIET_TYPES)}.")

    if recipe.prep_time_minutes <= 0:
        errors.append(f"prep_time_minutes must be > 0 (got {recipe.prep_time_minutes}).")
    if not recipe.base_ingredients:
        errors.append("base_ingredients must contain at least one ingredient.")
    if not recipe.prep_instructions:
        errors.append("prep_instructions must contain at least one instruction step.")

    # Duplicate ID / title check
    if existing_recipes:
        existing_ids = {r.id.strip() for r in existing_recipes}
        existing_titles = {" ".join(r.title.lower().split()) for r in existing_recipes}
        if recipe.id in existing_ids:
            errors.append(f"Duplicate recipe id '{recipe.id}' already exists in catalog.")
        if recipe.title.lower() in existing_titles:
            errors.append(f"Duplicate recipe title '{recipe.title}' already exists in catalog.")

    # 2. Allergen & Diet Cross-Check
    declared_base_allergens = set(recipe.base_allergens)
    diet_set = set(recipe.diet_types)

    for ing in recipe.base_ingredients:
        blob = _ingredient_scan_blob(ing.name, ing.unit, ing.tags)
        detected = detect_allergens_in_text(blob)
        ing_declared = {normalize_allergen_name(a) for a in ing.allergens if a and a.strip()}
        combined = detected.union(ing_declared)

        missing = combined - declared_base_allergens
        if missing:
            errors.append(
                f"Allergen contradiction: base ingredient '{ing.name}' implies {sorted(missing)}, "
                f"which is missing from base_allergens ({sorted(declared_base_allergens)})."
            )

        _check_diet_against_ingredient(ing.name, blob, detected, diet_set, errors)

    for finish in recipe.custom_finishes:
        for ing in finish.ingredients:
            blob = _ingredient_scan_blob(ing.name, ing.unit, ing.tags)
            detected = detect_allergens_in_text(blob)
            ing_declared = {normalize_allergen_name(a) for a in ing.allergens if a and a.strip()}
            combined = detected.union(ing_declared)
            undeclared_in_base = combined - declared_base_allergens
            if undeclared_in_base:
                errors.append(
                    f"Allergen safety risk: custom finish '{finish.name}' ({finish.for_biomarker}) "
                    f"ingredient '{ing.name}' contains {sorted(undeclared_in_base)} not declared in base_allergens."
                )
            _check_diet_against_ingredient(ing.name, blob, detected, diet_set, errors)

    if "vegan" in diet_set and "vegetarian" not in diet_set:
        warnings.append("Recipe is marked 'vegan' without 'vegetarian'; consider adding 'vegetarian' for group matching.")

    # 3. Macro & Clinical Flag Consistency Check
    macro_values = {
        "calories": recipe.calories,
        "protein_g": recipe.protein_g,
        "net_carbs_g": recipe.net_carbs_g,
        "fat_g": recipe.fat_g,
        "fiber_g": recipe.fiber_g,
        "saturated_fat_g": recipe.saturated_fat_g,
        "glycemic_load": recipe.glycemic_load,
    }
    for field_name, val in macro_values.items():
        if val < 0:
            errors.append(f"Macro '{field_name}' cannot be negative (got {val}).")
    if recipe.calories <= 0:
        errors.append(f"calories must be positive (got {recipe.calories}).")
    if recipe.saturated_fat_g > recipe.fat_g + 0.01:
        errors.append(
            f"Macro contradiction: saturated_fat_g ({recipe.saturated_fat_g}) exceeds total fat_g ({recipe.fat_g})."
        )

    atwater_net = 4.0 * recipe.protein_g + 4.0 * recipe.net_carbs_g + 9.0 * recipe.fat_g
    atwater_total = atwater_net + 4.0 * recipe.fiber_g
    low_bound = atwater_net * 0.80 - 30.0
    high_bound = atwater_total * 1.20 + 30.0
    if recipe.calories > 0 and not (low_bound <= recipe.calories <= high_bound):
        errors.append(
            f"Calorie sanity failure: calories={recipe.calories} kcal is inconsistent with macros "
            f"(expected roughly {atwater_net:.0f}-{atwater_total:.0f} kcal)."
        )

    # Clinical flag thresholds aligned with ConsensusEngine
    expected_low_sat_fat = recipe.saturated_fat_g <= LOW_SAT_FAT_MAX_G
    if strict_flags and recipe.is_low_saturated_fat != expected_low_sat_fat:
        errors.append(
            f"Clinical flag mismatch: is_low_saturated_fat={recipe.is_low_saturated_fat} "
            f"contradicts saturated_fat_g={recipe.saturated_fat_g} (threshold <= {LOW_SAT_FAT_MAX_G})."
        )
    elif recipe.is_low_saturated_fat and not expected_low_sat_fat:
        errors.append(
            f"Clinical flag mismatch: is_low_saturated_fat=True when saturated_fat_g={recipe.saturated_fat_g} > {LOW_SAT_FAT_MAX_G}."
        )

    expected_low_gl = recipe.glycemic_load <= LOW_GLYCEMIC_MAX
    if strict_flags and recipe.is_low_glycemic != expected_low_gl:
        errors.append(
            f"Clinical flag mismatch: is_low_glycemic={recipe.is_low_glycemic} "
            f"contradicts glycemic_load={recipe.glycemic_load} (threshold <= {LOW_GLYCEMIC_MAX})."
        )
    elif recipe.is_low_glycemic and not expected_low_gl:
        errors.append(
            f"Clinical flag mismatch: is_low_glycemic=True when glycemic_load={recipe.glycemic_load} > {LOW_GLYCEMIC_MAX}."
        )

    expected_high_fiber = recipe.fiber_g >= HIGH_SOLUBLE_FIBER_MIN_G
    if strict_flags and recipe.is_high_soluble_fiber != expected_high_fiber:
        errors.append(
            f"Clinical flag mismatch: is_high_soluble_fiber={recipe.is_high_soluble_fiber} "
            f"contradicts fiber_g={recipe.fiber_g} (threshold >= {HIGH_SOLUBLE_FIBER_MIN_G})."
        )
    elif recipe.is_high_soluble_fiber and recipe.fiber_g < 7.0:
        errors.append(
            f"Clinical flag mismatch: is_high_soluble_fiber=True when fiber_g={recipe.fiber_g} < 7.0."
        )

    if recipe.is_low_purine:
        for ing in recipe.base_ingredients:
            blob = _ingredient_scan_blob(ing.name, ing.unit, ing.tags)
            if _HIGH_PURINE_PATTERN.search(_sanitize_text_for_allergen_scan(blob)):
                errors.append(
                    f"Clinical flag mismatch: is_low_purine=True contradicts high-purine ingredient '{ing.name}'."
                )

    # 4. Custom Finishes Coverage
    finish_biomarkers: Set[str] = set()
    for finish in recipe.custom_finishes:
        code = finish.for_biomarker.strip().upper()
        finish.for_biomarker = code
        finish_biomarkers.add(code)
        if not finish.name.strip():
            errors.append(f"CustomFinish for '{code}' has an empty name.")
        if not finish.ingredients:
            errors.append(f"CustomFinish '{finish.name}' ({code}) must have at least one ingredient.")
        if not finish.mechanism_benefit.strip():
            errors.append(f"CustomFinish '{finish.name}' ({code}) must have a mechanism_benefit.")

    if require_core_finishes:
        missing_core = sorted(CORE_FINISH_BIOMARKERS - finish_biomarkers)
        if missing_core:
            errors.append(
                f"Missing custom_finishes for core abnormal biomarkers: {missing_core}."
            )

    return ValidationResult(
        valid=len(errors) == 0,
        recipe=recipe if not errors else None,
        errors=errors,
        warnings=warnings,
    )


def _check_diet_against_ingredient(
    ing_name: str,
    blob: str,
    detected_allergens: Set[str],
    diet_set: Set[str],
    errors: List[str],
) -> None:
    sanitized = _sanitize_text_for_allergen_scan(blob)
    has_meat = bool(_MEAT_POULTRY_PATTERN.search(sanitized))
    has_seafood = bool(_SEAFOOD_PATTERN.search(sanitized)) or bool({"fish", "shellfish"}.intersection(detected_allergens))
    has_dairy_or_egg = bool({"dairy", "egg"}.intersection(detected_allergens))
    has_bee_product = bool(_BEE_AND_ANIMAL_BYPRODUCT_PATTERN.search(sanitized))

    if has_meat:
        conflicting = sorted(diet_set.intersection({"vegan", "vegetarian", "pescatarian"}))
        if conflicting:
            errors.append(
                f"Diet contradiction: ingredient '{ing_name}' contains meat/poultry, incompatible with {conflicting}."
            )

    if has_seafood:
        conflicting = sorted(diet_set.intersection({"vegan", "vegetarian"}))
        if conflicting:
            errors.append(
                f"Diet contradiction: ingredient '{ing_name}' contains seafood/fish, incompatible with {conflicting}."
            )

    if (has_dairy_or_egg or has_bee_product) and "vegan" in diet_set:
        errors.append(
            f"Diet contradiction: ingredient '{ing_name}' contains animal-derived dairy/egg/honey, incompatible with 'vegan'."
        )


def validate_recipe_batch(
    candidates: Iterable[Union[Recipe, Dict[str, Any]]],
    existing_recipes: Optional[Sequence[Recipe]] = None,
    *,
    strict_flags: bool = True,
    require_core_finishes: bool = True,
) -> Tuple[List[Recipe], List[Tuple[str, List[str]]]]:
    """
    Validates a batch of candidate recipes, checking uniqueness against both
    existing catalog recipes and earlier accepted recipes in the same batch.
    Returns (accepted_recipes, rejected_summaries).
    """
    running_catalog: List[Recipe] = list(existing_recipes or [])
    accepted: List[Recipe] = []
    rejected: List[Tuple[str, List[str]]] = []

    for idx, raw in enumerate(candidates):
        label = (
            raw.id
            if isinstance(raw, Recipe)
            else str(raw.get("id") or raw.get("title") or f"candidate_{idx}")
            if isinstance(raw, dict)
            else f"candidate_{idx}"
        )
        res = validate_recipe(
            raw,
            existing_recipes=running_catalog,
            strict_flags=strict_flags,
            require_core_finishes=require_core_finishes,
        )
        if res.valid and res.recipe is not None:
            accepted.append(res.recipe)
            running_catalog.append(res.recipe)
        else:
            rejected.append((label, res.errors))

    return accepted, rejected

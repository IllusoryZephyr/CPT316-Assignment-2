:- module(rules, [
    unsafe_food/3,
    unsafe_reason/4,
    compostable/1,
    eligible_recipient/5,
    eligible_recipient/6,
    decide_action/5,
    decide_action/6
]).

:- use_module(recipients).
:- use_module(library(lists)).

/** <module> Core Food Redistribution & Safety Rule Engine

Implements declarative food-safety checks, compostability rules,
constraint-based recipient matching with backtracking, and
priority-ordered action decisions with human-readable explanations.
*/

%% unsafe_food(+Category, +HoursToExpiry, +StorageTempC) is semidet.
%
%  True when food is expired or stored outside its safe temperature range.
unsafe_food(_Category, Hours, _Temp) :-
    Hours =< 0, !.
unsafe_food(cooked, _Hours, Temp) :-
    max_safe_temp(cooked, MaxCold),
    min_hot_hold_temp(cooked, MinHot),
    Temp > MaxCold,
    Temp < MinHot, !.
unsafe_food(Category, _Hours, Temp) :-
    Category \= cooked,
    max_safe_temp(Category, MaxTemp),
    Temp > MaxTemp.

%% unsafe_reason(+Category, +Hours, +Temp, -Reason) is det.
unsafe_reason(Category, Hours, _Temp, Reason) :-
    Hours =< 0, !,
    format(string(Reason),
        'Expired ~w batch (hours_to_expiry: ~1f <= 0); unsafe for human consumption.',
        [Category, Hours]).
unsafe_reason(cooked, _Hours, Temp, Reason) :-
    max_safe_temp(cooked, MaxCold),
    min_hot_hold_temp(cooked, MinHot),
    Temp > MaxCold,
    Temp < MinHot, !,
    format(string(Reason),
        'Cooked food stored at ~1f C is in the temperature danger zone (~1f-~1f C).',
        [Temp, MaxCold, MinHot]).
unsafe_reason(Category, _Hours, Temp, Reason) :-
    max_safe_temp(Category, MaxTemp),
    Temp > MaxTemp, !,
    format(string(Reason),
        '~w food stored at ~1f C exceeds maximum safe temperature (~1f C).',
        [Category, Temp, MaxTemp]).
unsafe_reason(Category, _Hours, Temp, Reason) :-
    format(string(Reason),
        '~w food at ~1f C failed safety check.',
        [Category, Temp]).

%% compostable(+Category) is semidet.
%
%  Organic categories (cooked, produce, dairy) can be composted.
%  Sealed/packaged food is intentionally excluded so it routes to DISCARD.
compostable(cooked).
compostable(produce).
compostable(dairy).

%% halal_compatible(+NeedsHalal, +IsHalal) is semidet.
halal_compatible(false, _).
halal_compatible(true, true).

%% cold_storage_compatible(+Category, +HasColdStorage) is semidet.
cold_storage_compatible(Category, true) :-
    requires_cold_storage(Category), !.
cold_storage_compatible(Category, _) :-
    \+ requires_cold_storage(Category).

%% recipient_matches(+Category, +WeightKg, +Halal, +Allergens, +RecipientTerm) is semidet.
recipient_matches(Category, WeightKg, Halal, Allergens,
                  recipient(_Name, NeedsHalal, HasColdStorage, MaxCapacityKg, BlockedAllergens)) :-
    halal_compatible(NeedsHalal, Halal),
    cold_storage_compatible(Category, HasColdStorage),
    WeightKg =< MaxCapacityKg,
    \+ (member(Allergen, Allergens), member(Allergen, BlockedAllergens)).

%% eligible_recipient(+Category, +WeightKg, +Halal, +Allergens, -RecipientName) is nondet.
%
%  Unifies with each static recipient/5 fact satisfying halal, cold-storage,
%  capacity, and allergen-exclusion constraints.
eligible_recipient(Category, WeightKg, Halal, Allergens, RecipientName) :-
    recipient(RecipientName, NeedsHalal, HasColdStorage, MaxCapacityKg, BlockedAllergens),
    recipient_matches(Category, WeightKg, Halal, Allergens,
        recipient(RecipientName, NeedsHalal, HasColdStorage, MaxCapacityKg, BlockedAllergens)).

%% eligible_recipient(+Category, +WeightKg, +Halal, +Allergens, +RecipientList, -RecipientName) is nondet.
%
%  Unifies with each recipient term in RecipientList satisfying all constraints.
eligible_recipient(Category, WeightKg, Halal, Allergens, RecipientList, RecipientName) :-
    member(recipient(RecipientName, NeedsHalal, HasColdStorage, MaxCapacityKg, BlockedAllergens), RecipientList),
    recipient_matches(Category, WeightKg, Halal, Allergens,
        recipient(RecipientName, NeedsHalal, HasColdStorage, MaxCapacityKg, BlockedAllergens)).

%% urgent_expiry(+Category, +Hours) is semidet.
urgent_expiry(Category, Hours) :-
    urgent_window(Category, MaxHours),
    Hours =< MaxHours.

%% decide_action(+FoodTerm, -Action, -Priority, -MatchedRecipient, -Reason) is det.
%
%  Evaluates FoodTerm against the static recipient/5 facts in recipients.pl.
decide_action(FoodTerm, Action, Priority, MatchedRecipient, Reason) :-
    findall(
        recipient(Name, NeedsHalal, HasCold, MaxCap, Blocked),
        recipient(Name, NeedsHalal, HasCold, MaxCap, Blocked),
        DefaultRecipients
    ),
    decide_action(FoodTerm, DefaultRecipients, Action, Priority, MatchedRecipient, Reason).

%% decide_action(+FoodTerm, +RecipientList, -Action, -Priority, -MatchedRecipient, -Reason) is det.
%
%  FoodTerm = food(Category, WeightKg, Hours, Temp, Halal, Allergens, RiskScore).
%  Priority order:
%    1. Unsafe + compostable       -> COMPOST  (HIGH)
%    2. Unsafe + non-compostable   -> DISCARD  (HIGH)
%    3. Safe + urgent + eligible   -> DONATE   (HIGH)
%    4. Safe + urgent + no match   -> DISCOUNT (MEDIUM)
%    5. Safe + non-urgent          -> DISCOUNT (LOW)

% 1. Unsafe + Compostable -> COMPOST
decide_action(food(Category, _WeightKg, Hours, Temp, _Halal, _Allergens, _RiskScore),
              _RecipientList, 'COMPOST', 'HIGH', CompostSite, Reason) :-
    unsafe_food(Category, Hours, Temp),
    compostable(Category), !,
    compost_facility(CompostSite, _),
    unsafe_reason(Category, Hours, Temp, UnsafeMsg),
    format(string(Reason), '~w Organic item routed to ~w.', [UnsafeMsg, CompostSite]).

% 2. Unsafe + Non-compostable -> DISCARD
decide_action(food(Category, _WeightKg, Hours, Temp, _Halal, _Allergens, _RiskScore),
              _RecipientList, 'DISCARD', 'HIGH', 'None', Reason) :-
    unsafe_food(Category, Hours, Temp),
    \+ compostable(Category), !,
    unsafe_reason(Category, Hours, Temp, UnsafeMsg),
    format(string(Reason), '~w Non-compostable item must be safely discarded.', [UnsafeMsg]).

% 3. Safe + Urgent + Eligible Recipient -> DONATE
decide_action(food(Category, WeightKg, Hours, _Temp, Halal, Allergens, _RiskScore),
              RecipientList, 'DONATE', 'HIGH', RecipientName, Reason) :-
    urgent_expiry(Category, Hours),
    eligible_recipient(Category, WeightKg, Halal, Allergens, RecipientList, RecipientName), !,
    urgent_window(Category, WindowH),
    format(string(Reason),
        'Safe ~w food within ~1fh window (~1fh left); matches halal, cold-storage, capacity, and allergen requirements for ~w.',
        [Category, WindowH, Hours, RecipientName]).

% 4. Safe + Urgent + No Eligible Recipient -> DISCOUNT (MEDIUM)
decide_action(food(Category, WeightKg, Hours, _Temp, _Halal, _Allergens, _RiskScore),
              _RecipientList, 'DISCOUNT', 'MEDIUM', 'Campus Discount Corner', Reason) :-
    urgent_expiry(Category, Hours), !,
    format(string(Reason),
        'Safe ~w food (~1f kg, ~1fh left), but no charity matched all halal/cold-storage/capacity/allergen constraints; marked down for quick sale.',
        [Category, WeightKg, Hours]).

% 5. Safe + Long Shelf Life -> DISCOUNT (LOW)
decide_action(food(Category, _WeightKg, Hours, _Temp, _Halal, _Allergens, RiskScore),
              _RecipientList, 'DISCOUNT', 'LOW', 'Campus Discount Corner', Reason) :-
    format(string(Reason),
        'Safe ~w food with ample shelf life (~1fh remaining, risk score ~1f); offered at Campus Discount Corner.',
        [Category, Hours, RiskScore]).

:- module(rules, [
    unsafe_food/3,
    unsafe_reason/4,
    compostable/1,
    eligible_recipient/6,
    decide_action/6,
    decide_action/7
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

%% eligible_recipient(+Category, +WeightKg, +Halal, +Allergens, +Recipients, -Name) is nondet.
%  Backtracking tries the next charity whenever one of the constraints fails.
eligible_recipient(Category, Weight, Halal, Allergens, Recipients, Name) :-
    member(Recipient, Recipients),
    recipient_data(Recipient, Name, NeedsHalal, Cold, Max, Load, Blocked),
    halal_compatible(NeedsHalal, Halal),
    cold_storage_compatible(Category, Cold),
    has_capacity(Weight, Load, Max),
    \+ (member(Allergen, Allergens), memberchk(Allergen, Blocked)).

% Legacy standalone facts omit the load.
recipient_data(recipient(Name, H, C, Max, Load, Blocked), Name, H, C, Max, Load, Blocked).
recipient_data(recipient(Name, H, C, Max, Blocked), Name, H, C, Max, 0.0, Blocked).

eligible_compost_facility(Weight, Facilities, Name) :-
    member(Facility, Facilities),
    facility_data(Facility, Name, Max, Load),
    has_capacity(Weight, Load, Max).

facility_data(compost_facility(Name, Max, Load), Name, Max, Load).
facility_data(compost_facility(Name, Max), Name, Max, 0.0).

% Compare decimal weights without rejecting exact fits such as 0.1 + 0.2 kg.
has_capacity(Weight, Load, Max) :-
    Weight > 0,
    Load >= 0,
    rationalize(Weight) + rationalize(Load) =< rationalize(Max).

%% urgent_expiry(+Category, +Hours) is semidet.
urgent_expiry(Category, Hours) :-
    urgent_window(Category, MaxHours),
    Hours =< MaxHours.

%% decide_action(+Food, +Charities, -Action, -Priority, -Name, -Reason) is det.
%  Standalone callers may omit the facility list and the two condition flags.
decide_action(Food, Charities, Action, Priority, Name, Reason) :-
    default_compost_facilities(Facilities),
    decide_action(Food, Charities, Facilities, Action, Priority, Name, Reason).

%% decide_action(+Food, +Charities, +Facilities, -Action, -Priority, -Name, -Reason) is det.
%  Resolve the highest-priority rule before unifying the requested outputs.
%  Even a query with Action already bound cannot bypass the safety rules.
decide_action(Food, Charities, Facilities, Action, Priority, Name, Reason) :-
    batch_fields(Food, Batch, Sealed, Contaminated),
    Batch = food(Category, Weight, _, _, _, _, _),
    max_safe_temp(Category, _),
    Weight > 0,
    route(Batch, Sealed, Contaminated, Charities, Facilities, Decision),
    Decision = decision(Action, Priority, Name, Reason).

batch_fields(food(C, W, H, T, Halal, A, R), food(C, W, H, T, Halal, A, R), false, false).
batch_fields(food(C, W, H, T, Halal, A, R, S, X), food(C, W, H, T, Halal, A, R), S, X).

% Reported contamination takes precedence over temperature, expiry and capacity.
route(_, _, true, _, _, decision('DISCARD', 'HIGH', 'None', Reason)) :- !,
    Reason = "Reported contamination excludes this batch from redistribution and composting.".

route(food(Category, Weight, Hours, Temp, _, _, _), Sealed, false, _, Facilities, Decision) :-
    unsafe_food(Category, Hours, Temp), !,
    unsafe_reason(Category, Hours, Temp, Why),
    unsafe_destination(Sealed, Category, Weight, Facilities, Why, Decision).

route(food(Category, Weight, Hours, _, Halal, Allergens, _), _, false, Charities, _,
      decision('DONATE', 'HIGH', Name, Reason)) :-
    urgent_expiry(Category, Hours),
    eligible_recipient(Category, Weight, Halal, Allergens, Charities, Name), !,
    urgent_window(Category, Window),
    format(string(Reason),
        'Safe ~w food within ~1fh window (~1fh left) meets halal, cold-storage, capacity, and allergen requirements for ~w.',
        [Category, Window, Hours, Name]).

route(food(Category, Weight, Hours, _, _, _, _), _, false, _, _,
      decision('DISCOUNT', 'MEDIUM', 'Campus Discount Corner', Reason)) :-
    urgent_expiry(Category, Hours), !,
    format(string(Reason),
        'No charity met all requirements for this ~w kg ~w batch with ~1fh left. Discount for quick sale.',
        [Weight, Category, Hours]).

route(food(Category, _, Hours, _, _, _, Risk), _, false, _, _,
      decision('DISCOUNT', 'LOW', 'Campus Discount Corner', Reason)) :-
    format(string(Reason),
        'Safe ~w food has ample shelf life (~1fh remaining, risk score ~1f). Offer at Campus Discount Corner.',
        [Category, Hours, Risk]).

unsafe_destination(true, _, _, _, Why, decision('DISCARD', 'HIGH', 'None', Reason)) :- !,
    format(string(Reason), '~w Sealed items are excluded from composting.', [Why]).
unsafe_destination(false, Category, _, _, Why, decision('DISCARD', 'HIGH', 'None', Reason)) :-
    \+ compostable(Category), !,
    format(string(Reason), '~w Non-compostable item must be discarded.', [Why]).
unsafe_destination(false, _, Weight, Facilities, Why, decision('COMPOST', 'HIGH', Site, Reason)) :-
    eligible_compost_facility(Weight, Facilities, Site), !,
    format(string(Reason), '~w Organic item routed to ~w.', [Why, Site]).
unsafe_destination(false, _, _, _, Why, decision('DISCARD', 'HIGH', 'None', Reason)) :-
    format(string(Reason), '~w No compost facility has enough remaining capacity.', [Why]).

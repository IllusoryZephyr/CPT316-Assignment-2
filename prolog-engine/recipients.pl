:- module(recipients, [
    recipient/5,
    compost_facility/2,
    max_safe_temp/2,
    min_hot_hold_temp/2,
    requires_cold_storage/1,
    urgent_window/2
]).

/** <module> Domain Facts for Recipients & Food Safety Thresholds

Declarative knowledge base encoding human-donation recipients,
composting facilities, category temperature thresholds, and urgent
redistribution windows.
*/

%% recipient(+Name, +NeedsHalal, +HasColdStorage, +MaxCapacityKg, +BlockedAllergens) is nondet.
%
%  Human-donation charities and food banks in priority order.
%  Prolog backtracking automatically skips ineligible recipients
%  (e.g., allergen clash, missing cold storage, or exceeded capacity).
recipient('USM Student Food Bank',    true,  true,  15.0, [peanuts, tree_nuts]).
recipient('Penang Soup Kitchen',      true,  true,  20.0, [shellfish]).
recipient('Komtar Community Shelter', false, true,  25.0, [shellfish, pork]).
recipient('Sunshine Elderly Home',    true,  true,  12.0, [peanuts, dairy]).
recipient('Desasiswa Dry Pantry',     true,  false, 30.0, []).

%% compost_facility(+Name, +MaxCapacityKg) is det.
%
%  Kept separate from recipient/5 so compost centres are never
%  selected as human-donation targets.
compost_facility('USM Campus Compost Centre', 100.0).

%% max_safe_temp(+Category, -MaxTempC) is semidet.
max_safe_temp(cooked,   5.0).
max_safe_temp(dairy,    4.0).
max_safe_temp(produce,  15.0).
max_safe_temp(packaged, 35.0).

%% min_hot_hold_temp(+Category, -MinHotTempC) is semidet.
%
%  Cooked food kept at or above 60.0 C is safely hot-held.
min_hot_hold_temp(cooked, 60.0).

%% requires_cold_storage(+Category) is semidet.
requires_cold_storage(cooked).
requires_cold_storage(dairy).

%% urgent_window(+Category, -MaxHours) is semidet.
%
%  Batches within this remaining shelf-life window are prioritized
%  for immediate DONATE matching.
urgent_window(cooked,   6.0).
urgent_window(dairy,    12.0).
urgent_window(produce,  24.0).
urgent_window(packaged, 48.0).

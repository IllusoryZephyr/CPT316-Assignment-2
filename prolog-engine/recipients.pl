:- module(recipients, [
    default_recipients/1,
    compost_facility/2,
    max_safe_temp/2,
    min_hot_hold_temp/2,
    requires_cold_storage/1,
    urgent_window/2
]).

/** <module> Food Safety Thresholds & Reference Recipients

Declarative thresholds for food safety, compostability, and urgent
redistribution windows. Live recipient records are stored in SQLite
and passed by Python on each /evaluate request; default_recipients/1
is provided for standalone plunit testing.
*/

%% default_recipients(-RecipientList) is det.
%
%  Reference list of recipient(Name, NeedsHalal, HasColdStorage, MaxCapacityKg, BlockedAllergens)
%  used by unit tests.
default_recipients([
    recipient('USM Student Food Bank',    true,  true,  15.0, [peanuts, tree_nuts]),
    recipient('Penang Soup Kitchen',      true,  true,  20.0, [shellfish]),
    recipient('Komtar Community Shelter', false, true,  25.0, [shellfish, pork]),
    recipient('Sunshine Elderly Home',    true,  true,  12.0, [peanuts, dairy]),
    recipient('Desasiswa Dry Pantry',     true,  false, 30.0, [])
]).

%% compost_facility(+Name, +MaxCapacityKg) is det.
%
%  Kept separate from human-donation charities so compost centres are
%  never selected as DONATE targets.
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

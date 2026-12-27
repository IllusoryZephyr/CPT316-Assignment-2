:- use_module(library(plunit)).
:- use_module(server, [validate_request/4]).

:- begin_tests(server_contract).

valid_request_dict(_{
    item_name: "Nasi Lemak",
    category: "cooked",
    weight_kg: 4.5,
    hours_to_expiry: 3.0,
    storage_temp_c: 4.0,
    halal: true,
    allergens: ["peanuts", "egg"],
    donor_name: "Desasiswa Cafe A",
    risk_score: 65.0,
    recipients: [
        _{
            name: "Penang Soup Kitchen",
            needs_halal: true,
            has_cold_storage: true,
            max_capacity_kg: 20.0,
            current_load_kg: 2.5,
            blocked_allergens: ["shellfish"]
        }
    ],
    compost_facilities: [
        _{
            name: "USM Campus Compost Centre",
            max_capacity_kg: 100.0,
            current_load_kg: 10.0
        }
    ]
}).

expect_error(Dict, Kind) :-
    catch(
        validate_request(Dict, _Food, _Recipients, _Facilities),
        Error,
        true
    ),
    nonvar(Error),
    Error = error(Kind, _).

test(valid_request_is_normalized) :-
    valid_request_dict(Dict),
    validate_request(Dict, Food, Recipients, Facilities),
    assertion(Food == food(cooked, 4.5, 3.0, 4.0, true, [peanuts, egg], 65.0, false, false)),
    assertion(Recipients == [
        recipient('Penang Soup Kitchen', true, true, 20.0, 2.5, [shellfish])
    ]),
    assertion(Facilities == [
        compost_facility('USM Campus Compost Centre', 100.0, 10.0)
    ]).

test(default_compost_facility_is_used_when_omitted) :-
    valid_request_dict(Dict),
    del_dict(compost_facilities, Dict, _Removed, WithoutFacilities),
    validate_request(WithoutFacilities, _Food, _Recipients, Facilities),
    assertion(Facilities == [
        compost_facility('USM Campus Compost Centre', 100.0, 0.0)
    ]).

test(rejects_unknown_category) :-
    valid_request_dict(Dict),
    put_dict(category, Dict, "unknown", Invalid),
    expect_error(Invalid, invalid_value(category, _)).

test(rejects_non_positive_weight) :-
    valid_request_dict(Dict),
    put_dict(weight_kg, Dict, 0.0, Invalid),
    expect_error(Invalid, out_of_range(weight_kg, _, _)).

test(rejects_missing_item_name) :-
    valid_request_dict(Dict),
    del_dict(item_name, Dict, _Removed, Invalid),
    expect_error(Invalid, missing_field(item_name)).

test(rejects_blank_item_name) :-
    valid_request_dict(Dict),
    put_dict(item_name, Dict, "   ", Invalid),
    expect_error(Invalid, invalid_field(item_name)).

test(rejects_invalid_recipient_capacity) :-
    valid_request_dict(Dict),
    BadRecipient = _{
        name: "Broken Charity",
        needs_halal: true,
        has_cold_storage: true,
        max_capacity_kg: -1.0,
        current_load_kg: 0.0,
        blocked_allergens: []
    },
    put_dict(recipients, Dict, [BadRecipient], Invalid),
    expect_error(Invalid, out_of_range(max_capacity_kg, _, _)).

test(rejects_invalid_numeric_boundaries, [forall(member(Key-Value, [
    weight_kg-5001, hours_to_expiry-(-721), hours_to_expiry-8761,
    storage_temp_c-(-51), storage_temp_c-151, risk_score-(-1), risk_score-101
]))]) :-
    valid_request_dict(Dict),
    put_dict(Key, Dict, Value, Invalid),
    expect_error(Invalid, out_of_range(Key, _, _)).

test(rejects_null_donor_and_non_text_allergens) :-
    valid_request_dict(Dict),
    expect_error(Dict.put(donor_name, null), invalid_field(donor_name)),
    expect_error(Dict.put(allergens, [true]), invalid_field(allergens)).

test(rejects_missing_risk_and_malformed_inputs) :-
    valid_request_dict(Dict),
    del_dict(risk_score, Dict, _, Missing),
    expect_error(Missing, missing_field(risk_score)),
    expect_error(Dict.put(weight_kg, "1"), invalid_number(weight_kg)),
    expect_error(Dict.put(halal, "maybe"), invalid_boolean(halal)),
    expect_error(Dict.put(contaminated, null), invalid_boolean(contaminated)),
    expect_error(Dict.put(recipients, "invalid"), invalid_field(recipients)),
    expect_error(Dict.put(compost_facilities, [false]), invalid_json_object).

test(rejects_negative_load) :-
    valid_request_dict(Dict),
    Dict.compost_facilities = [Site],
    BadSite = Site.put(current_load_kg, -1),
    expect_error(Dict.put(compost_facilities, [BadSite]), out_of_range(current_load_kg, _, _)).

test(normalizes_allergens_and_preserves_recipient_name) :-
    valid_request_dict(Dict),
    Dict.recipients = [Charity],
    del_dict(current_load_kg, Charity, _, Legacy),
    Edited = Dict.put(_{category:" COOKED ", allergens:[" Peanuts "], sealed:true,
                        recipients:[Legacy.put(name, "  Campus  Pantry  ")], compost_facilities:[]}),
    validate_request(Edited, Food, Charities, Facilities),
    assertion(Food == food(cooked, 4.5, 3.0, 4.0, true, [peanuts], 65.0, true, false)),
    assertion(Charities == [recipient('Campus  Pantry', true, true, 20.0, 0.0, [shellfish])]),
    assertion(Facilities == []).

:- end_tests(server_contract).

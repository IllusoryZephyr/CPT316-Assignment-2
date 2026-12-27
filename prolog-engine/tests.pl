:- use_module(library(plunit)).
:- use_module(rules).
:- use_module(recipients).

:- begin_tests(food_rules).

test(halal_cooked_safe_urgent_donate_first_charity) :-
    default_recipients(Recipients),
    decide_action(food(cooked, 4.0, 3.0, 4.0, true, [egg], 55.0),
                  Recipients, Action, Priority, Recipient, _Reason),
    assertion(Action == 'DONATE'),
    assertion(Priority == 'HIGH'),
    assertion(Recipient == 'USM Student Food Bank').

test(peanut_allergen_backtracks_to_penang_soup_kitchen) :-
    default_recipients(Recipients),
    decide_action(food(cooked, 4.5, 3.0, 5.0, true, [peanuts, egg], 65.0),
                  Recipients, Action, Priority, Recipient, _Reason),
    assertion(Action == 'DONATE'),
    assertion(Priority == 'HIGH'),
    assertion(Recipient == 'Penang Soup Kitchen').

test(non_halal_cooked_backtracks_to_komtar_shelter) :-
    default_recipients(Recipients),
    decide_action(food(cooked, 5.0, 2.0, 4.0, false, [], 70.0),
                  Recipients, Action, Priority, Recipient, _Reason),
    assertion(Action == 'DONATE'),
    assertion(Priority == 'HIGH'),
    assertion(Recipient == 'Komtar Community Shelter').

test(hot_held_cooked_food_is_safe_and_donated) :-
    default_recipients(Recipients),
    decide_action(food(cooked, 3.0, 2.5, 65.0, true, [], 50.0),
                  Recipients, Action, Priority, Recipient, _Reason),
    assertion(Action == 'DONATE'),
    assertion(Priority == 'HIGH'),
    assertion(Recipient == 'USM Student Food Bank').

test(cooked_in_danger_zone_routes_to_compost) :-
    default_recipients(Recipients),
    decide_action(food(cooked, 4.0, 3.0, 25.0, true, [], 92.0),
                  Recipients, Action, Priority, Recipient, _Reason),
    assertion(Action == 'COMPOST'),
    assertion(Priority == 'HIGH'),
    assertion(Recipient == 'USM Campus Compost Centre').

test(expired_cooked_and_produce_route_to_compost) :-
    default_recipients(Recipients),
    decide_action(food(cooked, 2.0, 0.0, 4.0, true, [], 100.0),
                  Recipients, Action1, Priority1, Recipient1, _),
    assertion(Action1 == 'COMPOST'),
    assertion(Priority1 == 'HIGH'),
    assertion(Recipient1 == 'USM Campus Compost Centre'),
    decide_action(food(produce, 5.0, -1.0, 10.0, true, [], 100.0),
                  Recipients, Action2, Priority2, Recipient2, _),
    assertion(Action2 == 'COMPOST'),
    assertion(Priority2 == 'HIGH'),
    assertion(Recipient2 == 'USM Campus Compost Centre').

test(dairy_above_4c_routes_to_compost) :-
    default_recipients(Recipients),
    decide_action(food(dairy, 3.0, 8.0, 10.0, true, [dairy], 88.0),
                  Recipients, Action, Priority, Recipient, _Reason),
    assertion(Action == 'COMPOST'),
    assertion(Priority == 'HIGH'),
    assertion(Recipient == 'USM Campus Compost Centre').

test(expired_packaged_food_routes_to_discard) :-
    default_recipients(Recipients),
    decide_action(food(packaged, 6.0, -2.0, 24.0, true, [], 100.0),
                  Recipients, Action, Priority, Recipient, _Reason),
    assertion(Action == 'DISCARD'),
    assertion(Priority == 'HIGH'),
    assertion(Recipient == 'None').

test(safe_food_exceeding_all_capacities_routes_to_discount) :-
    default_recipients(Recipients),
    decide_action(food(cooked, 50.0, 3.0, 4.0, true, [], 60.0),
                  Recipients, Action, Priority, Recipient, _Reason),
    assertion(Action == 'DISCOUNT'),
    assertion(Priority == 'MEDIUM'),
    assertion(Recipient == 'Campus Discount Corner').

test(safe_packaged_long_shelf_life_routes_to_low_discount) :-
    default_recipients(Recipients),
    decide_action(food(packaged, 5.0, 120.0, 24.0, true, [], 12.0),
                  Recipients, Action, Priority, Recipient, _Reason),
    assertion(Action == 'DISCOUNT'),
    assertion(Priority == 'LOW'),
    assertion(Recipient == 'Campus Discount Corner').

test(cold_storage_constraint_excludes_dry_pantry_for_cooked) :-
    default_recipients(Recipients),
    % Produce (20kg, peanuts+shellfish) cannot go to USM/Penang/Komtar/Sunshine,
    % but CAN go to Desasiswa Dry Pantry (no cold storage needed, 30kg cap, no blocked allergens).
    decide_action(food(produce, 20.0, 10.0, 10.0, true, [peanuts, shellfish], 45.0),
                  Recipients, Action1, _, Recipient1, _),
    assertion(Action1 == 'DONATE'),
    assertion(Recipient1 == 'Desasiswa Dry Pantry'),
    % Cooked (26kg) exceeds all cold-storage charities (max 25kg) and cannot use Dry Pantry.
    decide_action(food(cooked, 26.0, 3.0, 4.0, true, [], 60.0),
                  Recipients, Action2, Priority2, _, _),
    assertion(Action2 == 'DISCOUNT'),
    assertion(Priority2 == 'MEDIUM').

test(custom_recipient_list_matches_high_capacity_charity) :-
    CustomRecipients = [
        recipient('Penang Bulk Relief', true, true, 60.0, [])
    ],
    decide_action(food(cooked, 50.0, 3.0, 4.0, true, [], 60.0),
                  CustomRecipients, Action, Priority, Recipient, _Reason),
    assertion(Action == 'DONATE'),
    assertion(Priority == 'HIGH'),
    assertion(Recipient == 'Penang Bulk Relief').

test(empty_recipient_list_falls_back_to_discount) :-
    decide_action(food(cooked, 4.0, 3.0, 4.0, true, [], 55.0),
                  [], Action, Priority, Recipient, _Reason),
    assertion(Action == 'DISCOUNT'),
    assertion(Priority == 'MEDIUM'),
    assertion(Recipient == 'Campus Discount Corner').

test(current_load_forces_backtracking_to_available_recipient) :-
    Recipients = [
        recipient('Already Full Charity', true, true, 10.0, 8.0, []),
        recipient('Available Charity', true, true, 12.0, 0.0, [])
    ],
    decide_action(food(cooked, 4.0, 3.0, 4.0, true, [], 55.0),
                  Recipients, Action, Priority, Recipient, _Reason),
    assertion(Action == 'DONATE'),
    assertion(Priority == 'HIGH'),
    assertion(Recipient == 'Available Charity').

test(dynamic_compost_facility_capacity_is_respected) :-
    Facilities = [
        compost_facility('Full Compost Site', 10.0, 10.0),
        compost_facility('Available Compost Site', 20.0, 0.0)
    ],
    decide_action(
        food(cooked, 5.0, 3.0, 25.0, true, [], 92.0),
        [],
        Facilities,
        Action,
        Priority,
        Recipient,
        _Reason
    ),
    assertion(Action == 'COMPOST'),
    assertion(Priority == 'HIGH'),
    assertion(Recipient == 'Available Compost Site').

test(unsafe_compost_without_capacity_is_discarded) :-
    Facilities = [compost_facility('Full Compost Site', 10.0, 10.0)],
    decide_action(
        food(produce, 5.0, 3.0, 25.0, true, [], 80.0),
        [],
        Facilities,
        Action,
        Priority,
        Recipient,
        Reason
    ),
    assertion(Action == 'DISCARD'),
    assertion(Priority == 'HIGH'),
    assertion(Recipient == 'None'),
    once(sub_string(Reason, _, _, _, 'No compost facility')).

test(cooked_boundary_temperatures_are_safe) :-
    assertion(\+ unsafe_food(cooked, 3.0, 5.0)),
    assertion(\+ unsafe_food(cooked, 3.0, 60.0)),
    assertion(unsafe_food(cooked, 3.0, 5.01)),
    assertion(unsafe_food(cooked, 3.0, 59.99)).

test(contamination_precedes_donation_and_compost) :-
    default_recipients(Recipients),
    forall(member(Temp, [4.0, 25.0]),
        decide_action(food(cooked, 4.0, 3.0, Temp, true, [], 1.0, false, true),
                      Recipients, 'DISCARD', 'HIGH', 'None', _)).

test(sealed_only_excludes_unsafe_food_from_composting) :-
    default_recipients(Recipients),
    decide_action(food(dairy, 2.0, 4.0, 4.0, true, [], 100.0, true, false),
                  Recipients, 'DONATE', 'HIGH', _, _),
    decide_action(food(dairy, 2.0, 4.0, 4.001, true, [], 0.0, true, false),
                  Recipients, 'DISCARD', 'HIGH', 'None', _).

test(unsafe_food_cannot_be_forced_into_a_donation, [fail]) :-
    default_recipients(Recipients),
    decide_action(food(cooked, 2.0, 0.0, 4.0, true, [], 0.0), Recipients, 'DONATE', _, _, _).

test(explicit_empty_compost_list_disables_fallback) :-
    decide_action(food(produce, 1.0, -1.0, 4.0, true, [], 80.0), [], [],
                  'DISCARD', 'HIGH', 'None', _).

test(decimal_capacity_exact_fit_and_overflow) :-
    Charities = [recipient('A', false, true, 0.3, 0.1, [])],
    decide_action(food(cooked, 0.2, 6.0, 4.0, true, [], 25.0), Charities, 'DONATE', 'HIGH', 'A', _),
    decide_action(food(cooked, 0.2001, 6.0, 4.0, true, [], 25.0), Charities, 'DISCOUNT', 'MEDIUM', _, _).

:- end_tests(food_rules).

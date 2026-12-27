:- module(server, [
    start_server/0,
    start_server/1,
    stop_server/0,
    stop_server/1,
    validate_request/4
]).

:- use_module(library(http/thread_httpd)).
:- use_module(library(http/http_dispatch)).
:- use_module(library(http/http_json)).
:- use_module(library(http/http_cors)).
:- use_module(library(http/http_header)).
:- use_module(rules).
:- use_module(recipients, [default_compost_facilities/1, max_safe_temp/2]).

:- set_setting(http:cors, [*]).

:- http_handler(root(health),   handle_health,   [method(get)]).
:- http_handler(root(evaluate), handle_evaluate, [method(post), method(options)]).

% Only register the blocking entry point when this file was loaded directly.
% Importing validate_request/4 from a test script must not launch a server.
:- if((prolog_load_context(file, File), source_file_property(File, load_context(_, user, _)))).
:- initialization(main, main).
:- endif.

%% start_server is det.
start_server :-
    start_server(8080).

%% start_server(+Port) is det.
start_server(Port) :-
    http_server(http_dispatch, [port(Port)]),
    format('SWI-Prolog Food Rule Engine listening on http://localhost:~w~n', [Port]),
    flush_output.

%% stop_server is det.
stop_server :-
    stop_server(8080).

%% stop_server(+Port) is det.
stop_server(Port) :-
    http_stop_server(Port, []).

%% main is det.
%
%  Entry point when launched directly via: swipl prolog-engine/server.pl
main :-
    start_server(8080),
    thread_get_message(_).

%% handle_health(+Request) is det.
handle_health(Request) :-
    cors_enable(Request, [methods([get])]),
    reply_json_dict(_{
        status: "ok",
        service: "swi-prolog-rule-engine",
        port: 8080
    }).

%% handle_evaluate(+Request) is det.
handle_evaluate(Request) :-
    memberchk(method(options), Request), !,
    cors_enable(Request, [methods([post, options])]),
    format('~n').

handle_evaluate(Request) :-
    cors_enable(Request, [methods([post, options])]),
    catch(read_request(Request, Result), error(Kind, Context), Result = invalid(Kind, Context)),
    reply_evaluation(Result).

read_request(Request, valid(Food, Charities, Facilities)) :-
    http_read_json_dict(Request, Dict),
    validate_request(Dict, Food, Charities, Facilities).

reply_evaluation(valid(Food, Charities, Facilities)) :-
    decide_action(Food, Charities, Facilities, Action, Priority, Recipient, Reason),
    atom_string(Recipient, Name),
    reply_json_dict(_{action:Action, priority:Priority, matched_recipient:Name, reason:Reason}).
reply_evaluation(invalid(Kind, Context)) :-
    (   Context = context(validate_request/4, Message), string(Message)
    ->  Detail = Message
    ;   Kind = syntax_error(_)
    ->  Detail = "Malformed JSON request."
    ;   message_to_string(error(Kind, Context), Detail)
    ),
    reply_json_dict(_{error_code:"INVALID_REQUEST", detail:Detail}, [status(400)]).

invalid(Kind, Format, Arguments) :-
    format(string(Message), Format, Arguments),
    throw(error(Kind, context(validate_request/4, Message))).

%% validate_request(+Dict, -Food, -Charities, -Facilities) is det.
%  Validate and convert each value once, preserving the order of candidates.
validate_request(Dict, Food, Charities, Facilities) :-
    require_object(Dict),
    required_name(Dict, item_name, _),
    required_name(Dict, donor_name, _),
    required(Dict, category, RawCategory),
    lower_text(category, RawCategory, Category),
    (   max_safe_temp(Category, _)
    ->  true
    ;   invalid(invalid_value(category, Category),
                'category must be cooked, dairy, produce or packaged.', [])
    ),
    number_field(Dict, weight_kg, 0, 5000, Weight),
    number_field(Dict, hours_to_expiry, -720, 8760, Hours),
    number_field(Dict, storage_temp_c, -50, 150, Temp),
    boolean_field(Dict, halal, Halal),
    text_list(Dict, allergens, Allergens),
    number_field(Dict, risk_score, 0, 100, Risk),
    optional_flag(Dict, sealed, Sealed),
    optional_flag(Dict, contaminated, Contaminated),
    Food = food(Category, Weight, Hours, Temp, Halal, Allergens, Risk, Sealed, Contaminated),
    required(Dict, recipients, RawCharities),
    require_list(recipients, RawCharities),
    maplist(charity, RawCharities, Charities),
    (   get_dict(compost_facilities, Dict, RawFacilities)
    ->  require_list(compost_facilities, RawFacilities),
        maplist(facility, RawFacilities, Facilities)
    ;   default_compost_facilities(Facilities)
    ).

charity(Dict, recipient(Name, NeedsHalal, Cold, Max, Load, Blocked)) :-
    destination(Dict, Name, Max, Load),
    boolean_field(Dict, needs_halal, NeedsHalal),
    boolean_field(Dict, has_cold_storage, Cold),
    text_list(Dict, blocked_allergens, Blocked).

facility(Dict, compost_facility(Name, Max, Load)) :-
    destination(Dict, Name, Max, Load).

destination(Dict, Name, Max, Load) :-
    require_object(Dict),
    required_name(Dict, name, Name),
    number_field(Dict, max_capacity_kg, 0, 10000, Max),
    (   get_dict(current_load_kg, Dict, _)
    ->  number_field(Dict, current_load_kg, 0, 10000, Load)
    ;   Load = 0.0
    ).

require_object(Value) :-
    ( is_dict(Value) -> true
    ; invalid(invalid_json_object, 'Expected a JSON object.', [])
    ).

required(Dict, Key, Value) :-
    ( get_dict(Key, Dict, Value) -> true
    ; invalid(missing_field(Key), 'Missing required field ~w.', [Key])
    ).

require_list(Key, Value) :-
    ( is_list(Value) -> true
    ; invalid(invalid_field(Key), '~w must be an array.', [Key])
    ).

% Trim only the edges. SQLite matches the full name including internal spaces.
trimmed_text(Value, Text) :-
    string(Value),
    split_string(Value, "", " \t\r\n", [Text]),
    Text \= "".

required_name(Dict, Key, Name) :-
    required(Dict, Key, Value),
    ( trimmed_text(Value, Text), string_length(Text, Length), Length =< 120
    -> atom_string(Name, Text)
    ;  invalid(invalid_field(Key), '~w must contain 1 to 120 characters.', [Key])
    ).

lower_text(Key, Value, Atom) :-
    ( trimmed_text(Value, Text) -> string_lower(Text, Lower), atom_string(Atom, Lower)
    ; invalid(invalid_field(Key), '~w requires non-empty text.', [Key])
    ).

text_list(Dict, Key, Values) :-
    ( get_dict(Key, Dict, Raw)
    -> require_list(Key, Raw), maplist(lower_text(Key), Raw, Values)
    ;  Values = []
    ).

number_field(Dict, Key, Min, Max, Value) :-
    required(Dict, Key, Raw),
    (   \+ number(Raw)
    ->  invalid(invalid_number(Key), '~w must be a number.', [Key])
    ;   memberchk(Key, [weight_kg, max_capacity_kg]), Raw =< 0
    ->  invalid(out_of_range(Key, Min, Max), '~w must be greater than zero.', [Key])
    ;   Raw >= Min, Raw =< Max
    ->  Value is float(Raw)
    ;   invalid(out_of_range(Key, Min, Max), '~w must be between ~w and ~w.', [Key, Min, Max])
    ).

optional_flag(Dict, Key, Value) :-
    ( get_dict(Key, Dict, _) -> boolean_field(Dict, Key, Value) ; Value = false ).

boolean_field(Dict, Key, Value) :-
    required(Dict, Key, Raw),
    (   memberchk(Raw, [true, "true", 1]) -> Value = true
    ;   memberchk(Raw, [false, "false", 0]) -> Value = false
    ;   invalid(invalid_boolean(Key), '~w must be a boolean.', [Key])
    ).

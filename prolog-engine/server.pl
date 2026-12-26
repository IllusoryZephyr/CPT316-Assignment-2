:- module(server, [
    start_server/0,
    start_server/1,
    stop_server/0,
    stop_server/1
]).

:- use_module(library(http/thread_httpd)).
:- use_module(library(http/http_dispatch)).
:- use_module(library(http/http_json)).
:- use_module(library(http/http_cors)).
:- use_module(library(http/http_header)).
:- use_module(rules).
:- use_module(recipients).

:- set_setting(http:cors, [*]).

:- http_handler(root(health),     handle_health,     [method(get)]).
:- http_handler(root(recipients), handle_recipients, [method(get)]).
:- http_handler(root(evaluate),   handle_evaluate,   [method(post), method(options)]).

:- initialization(main, main).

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

%% handle_recipients(+Request) is det.
handle_recipients(Request) :-
    cors_enable(Request, [methods([get])]),
    findall(
        _{
            name: Name,
            needs_halal: NeedsHalal,
            has_cold_storage: HasCold,
            max_capacity_kg: MaxCap,
            blocked_allergens: BlockedStrings
        },
        (
            recipient(Name, NeedsHalal, HasCold, MaxCap, BlockedAtoms),
            maplist(atom_string, BlockedAtoms, BlockedStrings)
        ),
        RecipientList
    ),
    reply_json_dict(_{recipients: RecipientList}).

%% handle_evaluate(+Request) is det.
handle_evaluate(Request) :-
    memberchk(method(options), Request), !,
    cors_enable(Request, [methods([post, options])]),
    format('~n').

handle_evaluate(Request) :-
    cors_enable(Request, [methods([post, options])]),
    catch(
        (
            http_read_json_dict(Request, Dict),
            extract_food_term(Dict, FoodTerm),
            ( get_dict(recipients, Dict, RawRecipients), is_list(RawRecipients) ->
                maplist(extract_recipient_term, RawRecipients, RecipientTerms),
                decide_action(FoodTerm, RecipientTerms, Action, Priority, MatchedRecipient, Reason)
            ;   decide_action(FoodTerm, Action, Priority, MatchedRecipient, Reason)
            ),
            reply_json_dict(_{
                action: Action,
                priority: Priority,
                matched_recipient: MatchedRecipient,
                reason: Reason
            })
        ),
        Error,
        (
            message_to_string(Error, Msg),
            reply_json_dict(
                _{error: "INVALID_REQUEST", detail: Msg},
                [status(400)]
            )
        )
    ).

%% extract_food_term(+Dict, -FoodTerm) is det.
%
%  Normalizes JSON dict values (Prolog strings, booleans, numbers)
%  into lowercase atoms and floats expected by decide_action/5.
extract_food_term(Dict, food(Category, WeightKg, Hours, Temp, Halal, Allergens, RiskScore)) :-
    get_required_key(Dict, category, RawCategory),
    normalize_atom(RawCategory, Category),
    get_required_key(Dict, weight_kg, RawWeight),
    to_float(RawWeight, WeightKg),
    get_required_key(Dict, hours_to_expiry, RawHours),
    to_float(RawHours, Hours),
    get_required_key(Dict, storage_temp_c, RawTemp),
    to_float(RawTemp, Temp),
    get_required_key(Dict, halal, RawHalal),
    normalize_bool(RawHalal, Halal),
    ( get_dict(allergens, Dict, RawAllergens) -> true ; RawAllergens = [] ),
    maplist(normalize_atom, RawAllergens, Allergens),
    ( get_dict(risk_score, Dict, RawRisk) -> to_float(RawRisk, RiskScore) ; RiskScore = 50.0 ).

get_required_key(Dict, Key, Value) :-
    ( get_dict(Key, Dict, Value) -> true
    ; throw(error(missing_field(Key), _))
    ).

normalize_atom(Value, LowerAtom) :-
    atom_string(Atom, Value),
    downcase_atom(Atom, LowerAtom).

to_float(Value, Float) :-
    number(Value), !,
    Float is float(Value).

normalize_bool(true, true) :- !.
normalize_bool(false, false) :- !.
normalize_bool("true", true) :- !.
normalize_bool("false", false) :- !.
normalize_bool(1, true) :- !.
normalize_bool(0, false) :- !.

%% extract_recipient_term(+Dict, -RecipientTerm) is det.
%
%  Preserves recipient Name capitalization as an atom while normalizing
%  booleans, capacity float, and lowercase allergen atoms.
extract_recipient_term(Dict, recipient(Name, NeedsHalal, HasCold, MaxCap, Blocked)) :-
    get_required_key(Dict, name, RawName),
    atom_string(Name, RawName),
    get_required_key(Dict, needs_halal, RawHalal),
    normalize_bool(RawHalal, NeedsHalal),
    get_required_key(Dict, has_cold_storage, RawCold),
    normalize_bool(RawCold, HasCold),
    get_required_key(Dict, max_capacity_kg, RawCap),
    to_float(RawCap, MaxCap),
    ( get_dict(blocked_allergens, Dict, RawBlocked) -> true ; RawBlocked = [] ),
    maplist(normalize_atom, RawBlocked, Blocked).

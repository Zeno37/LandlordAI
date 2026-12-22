// Link the installed evaluator to the new decision function. No rules are changed.
#include "policy8.hpp"
static Action decide8(const State& s,const Weights& w){return ev8::decide(s,w);}
#define choose decide8
#include "../../LandlordAI-Fast-v0.7/src/main.cpp"
#undef choose

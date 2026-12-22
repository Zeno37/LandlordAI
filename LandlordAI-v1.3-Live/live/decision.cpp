// One visible decision per process. No simulator, random draws or saved game access.
#include "../src/policy8.hpp"
#include <iostream>
#include <sstream>
#include <iomanip>

static int read_int(std::istream& in,int lo=0,int hi=1000000000) {
    int n;
    if (!(in >> n) || n<lo || n>hi) throw std::invalid_argument("invalid decision input");
    return n;
}

constexpr const char *ops[]={"pass","take","skip","reroll","remove","enable","disable"};
static void row(const ev8::Row& r){
    const auto& c=r.effect;
    std::cout<<"{\"type\":\""<<ops[int(r.a.op)]<<"\",\"slot\":"<<r.a.slot
        <<",\"name\":\""<<(r.target>0?NAME[r.target]:"")
        <<"\",\"score\":"<<r.score<<",\"credit\":"<<r.credit<<",\"base\":"<<(r.score-r.credit-c.bonus)
        <<",\"ev_bonus\":"<<c.bonus<<",\"reason\":\""<<c.reason<<"\",\"cash_ev\":";
    if(c.measured)std::cout<<c.cash;else std::cout<<"null";
    std::cout<<"}";
}
static void decide_one(std::istream& in){
    auto get=[&](int lo=0,int hi=1000000000){return read_int(in,lo,hi);};
    Weights w{};
    for (double &x:w)
        if (!(in>>x) || !std::isfinite(x) || x<.1 || x>2.5)
            throw std::invalid_argument("invalid policy weight");
    State s;
    s.phase=static_cast<Phase>(get(0,3));
    s.turn=get(); s.paid=get(); s.coins=get(-1000000000);
    s.rent=get(); s.left=get(); s.reroll=get(); s.roll_cost=get();
    s.remove=get(); s.remove_cost=get(); s.essence=get();
    s.hp=get(-1000000000); s.post=get(0,1); s.redraw=get();
    s.pack=get(0,N-1);
    const bool skip=get(0,1), roll=get(0,1);
    if (!roll) s.roll_cost=s.reroll+1;
    if (!skip) { s.last.force_take=1; s.pack=0; }
    s.nrecent=get(0,8);
    for (int i=0;i<s.nrecent;++i) s.recent[i]=get(-1000000000);
    for (int n=get(0,10000); n; --n)
        s.bag.push_back({get(0,NSYM-1),get(0,999999),get(-999999,999999),get(-999999,999999)});
    for(int i=get(0,10000);i;--i) s.remove_block[get(0,NSYM-1)]=true;
    for (int n=get(0,10000); n; --n) {
        int x=get(NSYM,N-1);
        s.items.push_back(x);
        s.owned[x]=true;
        s.enabled[x]=get(0,1);
        s.touched[x]=get(0,1);
    }
    s.noffers=get(0,MAX_OFFERS);
    for (int i=0;i<s.noffers;++i) s.offers[i]=get(1,N-1);
    std::string extra;
    if (in>>extra) throw std::invalid_argument("unexpected decision input");

    for(int i=0;i<s.noffers;++i){
        int x=s.offers[i];
        if((s.phase==Phase::Symbol && x>=NSYM)||(s.phase==Phase::Item&&(x<NSYM||x>=FIRST_ESSENCE))
            ||(s.phase==Phase::Essence&&x<FIRST_ESSENCE)) throw std::invalid_argument("offer kind");
    }
    ev8::Detail *dump=nullptr;
#ifdef EV8_EXPLAIN
    ev8::Detail detail;
    dump=&detail;
#endif
    const auto a=ev8::decide(s,w,dump,skip,roll);
    if (!legal(s,a) || (a.op==Op::Skip && !skip) || (a.op==Op::Reroll && !roll))
        throw std::invalid_argument("no supported legal action");
#ifdef EV8_EXPLAIN
    auto best=std::max_element(detail.rows.begin(),detail.rows.end(),[](auto& x,auto& y){return x.score<y.score;});
    if(best==detail.rows.end() || best->a.op!=a.op || best->a.slot!=a.slot)
        throw std::logic_error("score mismatch");
    const ev8::Forecast f(s);
    std::cout<<std::setprecision(15)<<std::boolalpha<<"{\"recommended\":";
    row(*best);
    std::cout<<",\"scores\":[";
    for(size_t i=0;i<detail.rows.size();++i){if(i)std::cout<<',';row(detail.rows[i]);}
    std::cout<<"],\"context\":{\"pressure\":"<<detail.pressure<<",\"danger\":"<<detail.danger
        <<",\"shortfall\":"<<detail.shortfall<<",\"avg\":"<<detail.avg<<",\"days\":"<<s.left
        <<",\"opening_gap\":"<<detail.opening<<",\"forecast\":{\"samples\":"<<f.samples
        <<",\"days\":"<<f.days<<",\"net\":"<<f.net<<",\"margin\":"<<f.margin
        <<",\"prob\":"<<f.prob<<",\"boss\":"<<f.boss<<",\"cash_only\":"<<f.cash_only
        <<",\"ready\":"<<f.ready<<"}}}\n";
#else
    std::cout<<ops[int(a.op)]<<' '<<a.slot<<'\n';
#endif
}
int main(int argc,char** argv) try {
    if (argc==2 && std::string(argv[1])=="--catalog") {
        for (auto n:WEIGHT_NAMES) std::cout<<n<<' ';
        std::cout<<'\n'<<NSYM<<' '<<FIRST_ESSENCE<<'\n';
        for (auto n:NAME) std::cout<<n<<' ';
        std::cout<<'\n';
        return 0;
    }

    if(argc==1)decide_one(std::cin);
    else if(argc==2&&std::string(argv[1])=="--stream"){
        std::string line;
        while(std::getline(std::cin,line)){
            if(line.empty())continue;
            std::istringstream input(line);decide_one(input);
        }
    }else return 2;
    return 0;
} catch (const std::exception& e) {
    std::cerr<<e.what()<<'\n';
    return 1;
}

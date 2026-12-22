// v1.3 live decision: one visible decision per call (or one per line with --stream).
// Same token protocol and output as LandlordAI-Fast-v0.8/live/decision.cpp, v1.0's decision10.cpp
// and v1.1/v1.2, so the v0.8 Python wrappers (fast_policy.py, manual.py, trial.py) work unchanged.
//
// Policy (v1.3 = the v1.2 stack with the round-4 policy network and the menu search extended past
// the 10th rent; v1.2 = the v1.1 stack on the completed v1.2 simulator, plus the removal gate):
//   1. policy network (policy_net.bin; v1.3: the round-4 net) + v0.8 heuristic opinion (same 709 weights),
//      16 Monte Carlo re-spins per candidate,
//   2. averaged with the ensemble networks ens1.bin..ens4.bin found next to this executable,
//   3. item toggles left alone (the v0.8 toggle rule measured harmful),
//   4. short look-ahead: 8 rollouts of 5 turns per candidate, scored by the network's win head,
//   5. play-time search at symbol, item and essence menus and at pack and pizza menus at every rent
//      (v1.3; v1.2 and LBAL11_LATE=0: only before the 10th rent), and at removal decisions before
//      the 10th rent: every candidate is played to the end 256*B times with the
//      v0.8 heuristic; the network's pick and the best challenger get 896*B more each, and up to
//      4096*B when it is close (B = LBAL11_BUDGET, default 2: twice the simulator's play.py
//      default, because the real game is not short of time);
//      the pick is replaced only if the challenger leads by more than 0.5pp AND it does not trail
//      on 2048 fresh, independent rollout pairs (a re-check that played no part in choosing it).
//   6. removal gate: with 20 or fewer symbols in the bag, only removals that cost nothing or pay back.
// The protocol line is read by v10::parse_live (src/v10/agent.hpp), the same code the simulator's
// live view (play ... live=1) uses, so simulated play and this program decide from identical states.
// Nothing hidden is read: rollouts and Monte Carlo re-spins use private random streams
// seeded from a hash of the visible state.
//
// Environment (all optional):
//   LBAL11_NET      policy network path            (default policy_net.bin next to this exe)
//   LBAL11_ENS      comma list of ensemble nets, or "none"   (default ens1.bin..ens4.bin present)
//   LBAL11_M        Monte Carlo re-spins per candidate, 1..256  (default 16, as measured)
//   LBAL11_THREADS  search threads, 1..256        (default: logical CPUs - 2)
//   LBAL11_SEARCH   0 = no play-time search (default 1)
//   LBAL11_BUDGET   search budget multiplier, 1..8 (default 2; 1 = the simulator's play.py default)
//   LBAL11_RMGATE   0 = no removal gate (default 1)
//   LBAL11_LATE     0 = menu search only before the 10th rent, as in v1.2 (default 1: at every rent)
//
// Build:  python -B build.py live     (fast_policy.exe and advisor_score.exe)
#include "../src/v10/agent.hpp"
#include "../src/forecast.hpp"
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <thread>


constexpr const char* ops[]={"pass","take","skip","reroll","remove","enable","disable"};
static v10::Net g_net;
static std::vector<v10::Net> g_ens_store;
static bool g_loaded=false;
static std::string g_dir;

static int env_int(const char* name,int def,int lo,int hi){
    const char* e=std::getenv(name);
    if(!e||!*e)return def;
    const int v=std::atoi(e);
    return v>=lo&&v<=hi?v:def;
}
static std::vector<std::string> split_list(const std::string& s){
    std::vector<std::string> out;std::string cur;
    for(char ch:s){if(ch==','){if(!cur.empty())out.push_back(cur);cur.clear();}else cur+=ch;}
    if(!cur.empty())out.push_back(cur);
    return out;
}
static bool file_exists(const std::string& p){std::ifstream f(p,std::ios::binary);return bool(f);}

static void load_nets(){
    if(g_loaded)return;
    std::string path=g_dir+"policy_net.bin";
    if(const char* e=std::getenv("LBAL11_NET"))path=e;
    if(!g_net.load(path))throw std::runtime_error("cannot load policy net "+path);
    if(g_net.nin!=v10::NF||!g_net.has_policy())throw std::runtime_error("policy net shape mismatch "+path);
    std::vector<std::string> files;
    if(const char* e=std::getenv("LBAL11_ENS")){
        if(std::string(e)!="none")files=split_list(e);
    }else{
        for(int i=1;i<=8;i++){const std::string p=g_dir+"ens"+std::to_string(i)+".bin";if(file_exists(p))files.push_back(p);}
    }
    g_ens_store.resize(files.size());
    v10::g_ens.clear();
    for(size_t i=0;i<files.size();i++){
        if(!g_ens_store[i].load(files[i])||g_ens_store[i].nin!=v10::NF||!g_ens_store[i].has_policy())
            throw std::runtime_error("cannot load ensemble net "+files[i]);
    }
    for(auto& e:g_ens_store)v10::g_ens.push_back(&e);
    v10::g_toggle_mode=1;
    v10::g_rm_gate=env_int("LBAL11_RMGATE",1,0,1);
    ev9::g_fix_item_resume=1;   // rollouts resumed from an item menu do not replay it
    const int hw=int(std::thread::hardware_concurrency());
    v10::g_xs_threads=env_int("LBAL11_THREADS",std::max(1,hw-2),1,256);
    g_loaded=true;
}
static uint64_t state_hash(const State& s){return v10::live_hash(s);}

// The v1.3 configuration (see LandlordAI-v1.3/说明.md).
static void configure(v10::Agent& A){
    A.cfg.mode=3;
    A.cfg.mc={env_int("LBAL11_M",16,1,256),1};
    A.cfg.hyb_k=8;A.cfg.hyb_h=5;A.cfg.hyb_m=8;A.cfg.hyb_beta=160.;
    if(env_int("LBAL11_SEARCH",1,0,1)){
        A.cfg.xs=2;A.cfg.xs_hi=.97;A.cfg.xs_tau=.005;
        A.cfg.xs_pmax = env_int("LBAL11_LATE",1,0,1) ? 99 : 9;   // v1.3: also search after the 10th rent; LBAL11_LATE=0 = v1.2 behaviour
        const int b=env_int("LBAL11_BUDGET",2,1,8);
        A.cfg.xs_k0=256*b;A.cfg.xs_k1=896*b;
        A.cfg.xs_adapt=1;A.cfg.xs_k2=1024*b;A.cfg.xs_kmax=4096*b;A.cfg.xs_z=1.5;
        A.cfg.xs_v=2048;A.cfg.xs_vth=0.;
        A.cfg.xs_man=1;A.cfg.xs_mn=99;A.cfg.xs_mpmax=9;
        A.cfg.xs_pack=1;
    }else A.cfg.xs=0;
}

#ifdef EV10_EXPLAIN
static void row(const Action& a,int target,double score,double delta,double prior,double cash,bool measured){
    std::cout<<"{\"type\":\""<<ops[int(a.op)]<<"\",\"slot\":"<<a.slot
             <<",\"name\":\""<<(target>0?NAME[target]:"")
             <<"\",\"score\":"<<score<<",\"credit\":"<<delta<<",\"base\":"<<prior
             <<",\"ev_bonus\":0,\"reason\":\"v1.1\",\"cash_ev\":";
    if(measured)std::cout<<cash;else std::cout<<"null";
    std::cout<<"}";
}
static int target_of(const State& s,const Action& a){
    switch(a.op){
        case Op::Take:return s.offers[a.slot];
        case Op::Remove:return s.bag[a.slot].name;
        case Op::Enable:case Op::Disable:return s.items[a.slot];
        default:return 0;
    }
}
#endif

static void decide_one(std::istream& in){
    Weights w{};bool skip=false,roll=false;
    // The protocol line and the rebuild of what the bridge does not send (shared with the simulator's live view).
    State s=v10::parse_live(in,w,skip,roll);
    load_nets();
    // A detached game shell around the visible state. Its own random streams are never used:
    // previews are deterministic, Monte Carlo spins and rollouts use private re-keyed streams.
    lab::Run g(state_hash(s),false,w);
    g.s=s;
    g.it_n=1+int(s.enabled[id::bag_of_holding]);g.it_i=0;   // Bag of Holding: a second item menu follows the first
    v10::Agent A;A.net=&g_net;
    configure(A);
    v10::tl_agent=&A;
    Action a{Op::Pass};
    v10::Cands c;std::vector<float> L,delta;int choice=-1,anchor=-1;
    bool toggled=false;
    if(s.phase==Phase::Manage&&v10::heuristic_toggle(s,w,a))toggled=true;
    else if(s.phase==Phase::Manage&&s.remove<s.remove_cost)a={Op::Pass};
    else{
        choice=v10::policy_scores(s,w,g,A,c,L,&delta);
        if(choice<0)a=s.phase==Phase::Manage?Action{Op::Pass}:Action{Op::Skip};
        else{
            anchor=choice;
            if(c.size()>1&&A.cfg.xs){
                const v10::Cands keep=c;
                const std::vector<float> keepL=L;
                choice=v10::xsearch(A,s,g,keep,choice,&keepL);
                c=keep;
            }
            a=c.a[choice];
        }
    }
    v10::tl_agent=nullptr;
    if(!legal(s,a)||(a.op==Op::Skip&&!skip)||(a.op==Op::Reroll&&!roll))
        throw std::invalid_argument("no supported legal action");
#ifdef EV10_EXPLAIN
    // Heuristic detail supplies the cash estimates and the rent context.
    ev9::Detail det;
    ev9::decideCore(s,w,&det);
    auto cash_of=[&](const Action& x,double& cash)->bool{
        for(const auto& r:det.rows)if(r.a.op==x.op&&r.a.slot==x.slot){cash=r.effect.cash;return r.effect.measured;}
        return false;
    };
    std::cout<<std::setprecision(15)<<std::boolalpha<<"{\"recommended\":";
    double top=-1e30;
    for(float v:L)top=std::max(top,double(v));
    auto emit=[&](const Action& x,double score,double d){
        double cash=0;const bool m=cash_of(x,cash);
        row(x,target_of(s,x),score,d,score-d,cash,m);
    };
    if(toggled||choice<0||c.size()<=1){
        emit(a,toggled?(top>-1e29?top+1:1.):1.,0.);
        std::cout<<",\"scores\":[";
        emit(a,toggled?(top>-1e29?top+1:1.):1.,0.);
        for(size_t k=0;k<c.size();k++)if(L[k]>-1e29f&&!(c.a[k].op==a.op&&c.a[k].slot==a.slot)){std::cout<<',';emit(c.a[k],L[k],delta[k]);}
    }else{
        emit(a,std::max(double(L[choice]),top+1e-6),delta[choice]);
        std::cout<<",\"scores\":[";
        bool first=true;
        for(size_t k=0;k<c.size();k++){
            if(L[k]<=-1e29f)continue;
            if(!first)std::cout<<',';first=false;
            // The chosen row must carry the maximum score (the search may pick a non-argmax).
            const double sc=int(k)==choice?std::max(double(L[k]),top+1e-6):double(L[k]);
            emit(c.a[k],sc,delta[k]);
        }
    }
    (void)anchor;
    const ev8::Forecast f(s);
    std::cout<<"],\"context\":{\"pressure\":"<<det.pressure<<",\"danger\":"<<det.danger
             <<",\"shortfall\":"<<det.shortfall<<",\"avg\":"<<det.avg<<",\"days\":"<<s.left
             <<",\"opening_gap\":"<<det.opening<<",\"forecast\":{\"samples\":"<<f.samples
             <<",\"days\":"<<f.days<<",\"net\":"<<f.net<<",\"margin\":"<<f.margin
             <<",\"prob\":"<<f.prob<<",\"boss\":"<<f.boss<<",\"cash_only\":"<<f.cash_only
             <<",\"ready\":"<<f.ready<<"}}}\n";
#else
    (void)anchor;
    std::cout<<ops[int(a.op)]<<' '<<a.slot<<'\n';
#endif
}

int main(int argc,char** argv) try{
    {
        std::string p=argv[0];
        const auto k=p.find_last_of("/\\");
        g_dir=k==std::string::npos?std::string():p.substr(0,k+1);
    }
    if(argc==2&&std::string(argv[1])=="--catalog"){
        for(auto n:WEIGHT_NAMES)std::cout<<n<<' ';
        std::cout<<'\n'<<NSYM<<' '<<FIRST_ESSENCE<<'\n';
        for(auto n:NAME)std::cout<<n<<' ';
        std::cout<<'\n';
        return 0;
    }
    if(argc==1)decide_one(std::cin);
    else if(argc==2&&std::string(argv[1])=="--stream"){
        std::string line;
        while(std::getline(std::cin,line)){
            if(line.empty())continue;
            std::istringstream input(line);decide_one(input);
            std::cout.flush();
        }
    }else return 2;
    return 0;
}catch(const std::exception& e){
    std::cerr<<e.what()<<'\n';
    return 1;
}

#pragma once
#include <optional>
#include "forecast.hpp"
#include <cstdlib>
namespace ev8 {
using namespace rank5;
// Production defaults are locked after the separate selection run.
enum Module { Dice=1, Urgent=2, Maturity=4, ProtectGambler=8, Convert=16, Coffee=32,
              Density=64, RerollCash=128 };
#ifdef EV8_TEST
inline const int mask=[](){const char* q=std::getenv("LBAL8_TEST_MASK");return q?std::atoi(q):0;}();
#else
inline constexpr int mask=Dice|ProtectGambler|Maturity;
#endif
struct Change {
    double bonus=0.,cash=0.;
    const char* reason="";
    bool measured=false;
    void apply(double add,double ev,const char* why,bool enabled){
        if(enabled && std::abs(add)>1e-10){reason=why;bonus+=add;}
        measured=true;cash+=ev;
    }
};
struct Row { Action a; int target; double score,credit; Change effect; };
struct Detail {
    std::vector<Row> rows;
    double pressure=0,danger=0,shortfall=0,avg=0;int opening=0;
};
// Marginal probability of cashing an accumulated Gambler, conditional on the
// bag's size and existing dice. Estimate only, no future board is requested.
inline double diceBenefit(const Rank& r,int die){
    using namespace id;
    if(r.on[lucky_dice]||r.on[lucky_dice_essence]||!r.count[id::gambler])return 0;
    int amount=0;
    for(auto a:r.s.bag)if(a.name==id::gambler && a.age>=12)amount+=2*a.age;
    if(!amount)return 0.;
    const bool redraw=r.on[reroll]||r.on[reroll_essence];
    const int n=std::max(20,r.n+1),h=std::clamp(r.s.left,1,6);
    const double pg=20./n,both=19./(n-1);
    auto hit=[&](int x){return x==d3?(redraw?1./9:1./3):(redraw?2./25:1./5);};
    double miss=1.;
    for(auto a:r.s.bag)if(a.name==d3||a.name==d5)miss*=1.-both*hit(a.name);
    const double before=1.-pg*(1.-miss),after=before-pg*miss*both*hit(die);
    return amount*(std::pow(before,h)-std::pow(after,h));
}
inline double urgency(const Forecast& f,double cash){
    if(!f.ready || f.prob>=.975 || f.margin>3.*f.scale)return 0.;
    return std::clamp((f.chance(cash)-f.prob)*5.,-2.6,2.6);
}
inline double rollScore(const Rank& r){
    const auto& s=r.s;const auto& w=r.w;
    int spare=s.reroll-s.roll_cost;
    double q=-1.23+w[Roll]*.55+.78*s.post*w[RollPost]+.64*r.pressure*w[RollNeed]
        +.24*std::min(5,spare)*w[RollStock]-.1*s.redraw-.4*(!s.post&&!spare&&r.pressure<.8);
    if(s.roll_cost>1)q-=.6;
    q+=credit::bonus(w,s.turn,-2);
    if(r.danger>0 && r.shortfall>0)
        q+=r.danger*w[RentRoll]*std::min(2.,.5+.16*r.shortfall);
    return q;
}
inline double skipScore(const Rank& r){
    const auto& s=r.s;const auto& on=r.on;const auto& w=r.w;
    const bool sym=s.phase==Phase::Symbol;
    double q=sym?.37*on[pink_pepper]+1.1*on[pink_pepper_essence]:0.;
    if(sym)q+=credit::bonus(w,s.turn,-1);
    if(sym && r.danger>0)q+=r.danger*w[RentCash]*.51*(2*on[pink_pepper]+10*on[pink_pepper_essence]);
    if(r.opening_gap>0)q-=w[Opening]*2.*std::min(3.,double(r.opening_gap)/r.days);
    return q;
}
inline Change symbolChange(const Rank& r,const Forecast* f,int x){
    Change c;
    const auto& s=r.s; const auto& on=r.on;
    if(x==d3||x==d5){
        const double ev=diceBenefit(r,x);
        if(ev>0)c.apply(std::min(5.,ev/5.),ev,"dice",mask&Dice);
    }
    if(!f||!f->ready||s.coins>=s.rent)return c;
    const double d=f->days,draw=20./std::max(20,r.n+1);
    const double displacement=r.n>=20?std::max(.5,f->net/20.):on[lemon]?1.:0.;
    const double hit=1.-std::pow(1.-draw,d);
    const int cap=(on[capsule_machine]?2:1)*(on[capsule_machine_essence]?3:1);
    if(x==lucky_capsule||x==tedium_capsule||x==chemical_seven||x==bubble){
        double raw=(x==bubble?2.*std::min(3.,draw*d):hit*(x==chemical_seven?7:x==lucky_capsule?10*cap:5*cap));
        const double ev=raw-(x==bubble?std::min(3.,draw*d):hit)*displacement;
        c.apply(urgency(*f,ev),ev,"rescue",mask&Urgent);
    }else if(x==coal||x==frozen_fossil||x==golem){
        const double ev=-displacement*draw*std::min(d,x==golem?4.:d);
        c.apply(urgency(*f,ev)*.75,ev,"slow",mask&Maturity);
    }else if(x==sand_dollar && s.remove>=s.remove_cost && r.n>=20){
        // Only a management decision actually redeems a Sand Dollar.
        if(r.danger>0&&(mask&Convert)){
            c.apply(urgency(*f,10.)*.45,10.,"cash",true);c.measured=false;
        }
    }else if(r.n>=22 && !rank5::prior.temporary[x] && !rank5::prior.future[x] &&
             !rank5::prior.consumable[x] && r.count[x]==0 && r.links(rank5::prior.pairs,x)==0 &&
             r.links(rank5::prior.multipliers,x)==0 && rank5::prior.base[x]<=1.5 &&
             rank5::prior.boosts[x].empty() && rank5::prior.base[x]>=0. && !c.measured){
        const double ev=draw*d*(rank5::prior.base[x]-displacement);
        if(ev<0)c.apply(std::max(-1.,ev*.13),ev,"crowding",mask&Density);
    }
    return c;
}
inline Action decide(const State& s,const Weights& w,Detail* info=nullptr,bool skip=true,bool roll=true){
    if(!info && !mask)return ::choose(s,w);
    if(!info && s.phase==Phase::Manage && !(mask&(ProtectGambler|Convert)))return ::choose(s,w);
    if(!info && s.phase==Phase::Item)return ::choose(s,w);
    if(!info && s.phase==Phase::Essence && !(mask&Coffee))return ::choose(s,w);
    if(!info && s.phase==Phase::Manage && s.items.empty() && s.remove<s.remove_cost)return {Op::Pass};
    Rank r(s,w);
    const auto& on=s.enabled;
    if(info){
        info->pressure=r.pressure;info->danger=r.danger;info->shortfall=r.shortfall;
        info->opening=r.opening_gap;info->avg=r.avg;
    }
    Action best{Op::Pass};double high=-1.e99;
    auto record=[&](Action a,int x,double q,double credit=0.,Change c=Change{}){
        q+=c.bonus;
        if(info)info->rows.push_back({a,x,q,credit,c});
        if(q>high){high=q;best=a;}
    };
    std::optional<Forecast> estimate;
    const bool wants=(s.coins<s.rent && s.paid<12 && s.nrecent>=4);
    if(s.phase==Phase::Manage){
        record({Op::Pass},-1,0.);
        const int n=r.n;
        if(s.remove>=s.remove_cost){
            double cutoff=1.30*w[Discard]+.41*w[Slack]*std::clamp(n-20,-6,2)
                +.2*w[Stock]*std::min(4,s.remove-s.remove_cost)+.62*r.late;
            for(int i=0;i<n;i++)if(can_remove(s,i)){
                auto a=s.bag[i];int x=a.name;
                double q=cutoff-r.token(x,true)-a.bonus;
                if(prior.temporary[x]||x==coal||x==frozen_fossil)
                    q-=w[Protect]*(2.+std::min(8,a.age)*.36);
                if(n<=20&&!prior.hazard[x])q-=2.2;
                if(n>20&&x==sand_dollar)q+=1.55*r.pressure;
                if(n>20&&x==jellyfish)q+=1.35;
                if(r.danger>0){
                    int payout=10*(x==sand_dollar)+6*on[gray_pepper]+36*on[gray_pepper_essence];
                    if(payout>0)q+=w[CashOut]*r.danger*std::min(10.,payout*.9);
                }
                if(n>20&&s.remove>s.remove_cost)
                    q+=w[ThinDeck]*std::min(1.6,(s.remove-s.remove_cost)*.22+.51*r.danger);
                Change c;
                const double payout=10*(x==sand_dollar)+6*on[gray_pepper]+30*on[gray_pepper_essence];
                if(payout>0){
                    if((mask&Convert)&&wants&&s.left<=3&&!estimate)estimate.emplace(s);
                    c.apply(estimate?urgency(*estimate,payout)*.7:0.,payout,"cash",mask&Convert);
                }
                if((mask&ProtectGambler)&&x==id::gambler && a.age>=12 && !on[lucky_dice]&&!on[lucky_dice_essence]){
                    c.bonus=-std::max(0.,q);c.reason="dice";
                }
                record({Op::Remove,i},x,q,0.,c);
            }
        }
        for(int i=0;i<int(s.items.size());++i)if(can_switch(s,i)){
            int x=s.items[i];bool active=on[x];
            record({active?Op::Disable:Op::Enable,i},x,(active?-1:1)*r.activeBenefit(x));
        }
        return best;
    }
    const bool sym=s.phase==Phase::Symbol;
    bool compute=info || (wants && ((sym && (mask&(Urgent|Convert|Density|RerollCash)))||
                            (s.phase==Phase::Essence&&(mask&Coffee))));
    if(!compute && sym && wants && (mask&Maturity))
        for(int j=0;j<s.noffers;++j)
            if(in(s.offers[j],{coal,frozen_fossil,golem})){compute=true;break;}
    if(compute)estimate.emplace(s);
    for(int i=0;i<s.noffers;i++){
        int x=s.offers[i];
        double q=sym?r.token(x,false):r.itemScore(x);
        Change c;
        if(sym)c=symbolChange(r,estimate?&*estimate:nullptr,x);
        if(!sym && x==coffee_essence && estimate && (estimate->ready||estimate->cash_only)){
            const double ev=2.*std::max(0.,estimate->net);
            c.apply(urgency(*estimate,ev),ev,"coffee",(mask&Coffee)&&wants);
        }
        record({Op::Take,i},x,q,credit::bonus(w,s.turn,x),c);
    }
    if(skip&&can_skip(s)){
        Change c;
        const double cash=2*on[pink_pepper]+20*on[pink_pepper_essence];
        if(sym&&cash>0)c.apply(estimate?urgency(*estimate,cash)*.5:0.,cash,"cash",mask&RerollCash);
        record({Op::Skip},-1,skipScore(r),sym?credit::bonus(w,s.turn,-1):0.,c);
    }
    if(roll&&can_roll(s)){
        Change c;
        const double cash=6*on[lime_pepper]+30*on[lime_pepper_essence];
        if(cash>0)c.apply(estimate?urgency(*estimate,cash)*.8:0.,cash,"cash",mask&RerollCash);
        record({Op::Reroll},-1,rollScore(r),credit::bonus(w,s.turn,-2),c);
    }
    return best;
}
} // namespace ev8

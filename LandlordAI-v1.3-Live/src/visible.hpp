#pragma once
// Read-only features. No seed, next spin or slot outcome enters the policy.
#include "../../LandlordAI-Fast-v0.7/src/policy.hpp"
namespace ev8 {
using namespace id;
constexpr int NF=44;
using Features=std::array<double,NF>;
inline Features visible(const State& s){
    Counts freq{};
    const auto& on=s.enabled;
    const double n=double(s.bag.size()), draw=20./std::max(n,20.);
    const int horizon=std::clamp(s.left,1,12), k=s.nrecent;
    double mean=0,trim=0,high=0,lo=1e12,sd=0,last=0;
    for(int i=0;i<k;i++){
        double x=std::clamp(double(s.recent[i])-1.,-30.,750.);
        mean+=x; high=std::max(high,x);lo=std::min(lo,x);sd+=x*x;
        if(i>=k-3)last+=x;
    }
    if(!k)lo=0;
    trim=k>1?(mean-high)/(k-1):mean;
    mean/=std::max(1,k);
    last/=std::max(1,std::min(3,k));
    sd=std::sqrt(std::max(0.,sd/std::max(1,k)-mean*mean));
    double sum=0,perm=0,top=0,weak=0,burst=0,coalSoon=0,multi=0,link=0,buffs=0;
    double animals=0, grow=0,arrows=0,chips=0,timers=0;
    for(auto a:s.bag){
        const int x=a.name;
        ++freq[x];
        double z=std::clamp(rank5::prior.base[x]+a.bonus,-3.,60.);
        if(x!=dud && z<=1)weak++;
        sum+=z;top=std::max(top,z);perm+=std::clamp(a.bonus,-10,60);
        grow+=rank5::prior.future[x];
        if(x==coal && a.age+horizon>=(on[time_machine]?15:20))coalSoon++;
        if(x==rabbit||x==wine)timers+=std::min(a.age,10)/10.;
        if(x==bronze_arrow||x==silver_arrow||x==golden_arrow)
            arrows+=x==bronze_arrow?1:x==silver_arrow?2:3;
        if(x==gambler)chips+=std::min(a.age,60);
        if(rank5::prior.temporary[x])burst+=rank5::prior.burst[x];
    }
    for(auto a:s.bag){
        const int x=a.name;
        for(auto e:rank5::prior.pairs[x])link+=e.amount*std::min(freq[e.target],2);
        for(auto e:rank5::prior.multipliers[x])multi+=e.amount*std::min(freq[e.target],3);
        for(auto e:rank5::prior.boosts[x])if(on[e.target])buffs+=e.amount;
        animals+=x==wolf||x==rabbit||x==dog||x==owl||x==cat;
    }
    const double days=horizon, dice=freq[d3]+freq[d5], diamonds=freq[diamond];
    const double paid=std::min(12,s.paid);
    Features f={1.,mean,trim,lo,high,sd,last,days,paid,paid*paid,
        draw*sum,draw*perm,top,draw*weak,std::max(20.-n,0.),std::min(20.,std::max(n-20,0.)),
        draw*burst,draw*grow,draw*draw*link,draw*draw*multi,draw*buffs,draw*coalSoon,
        draw*arrows,draw*draw*arrows*sum/20.,draw*arrows*top,draw*freq[wildcard],
        draw*diamonds,draw*diamonds*diamonds,draw*freq[dud],draw*timers,
        draw*animals*freq[beastmaster],draw*chips*std::min(dice,2.),draw*freq[spirit],
        draw*freq[rabbit],draw*freq[wolf],draw*dice,draw*freq[coal],double(s.items.size()),
        double(std::min(s.remove,6)),double(std::min(s.reroll,6)),days*paid,days*trim,
        days*sum*draw,double(k)};
    return f;
}
inline int group(int left){return left<=1?0:left<=3?1:left<=6?2:3;}
}

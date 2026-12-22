#pragma once
#include "visible.hpp"
#include "rent_heads.hpp"
namespace ev8 {
struct Forecast {
    bool ready=false,boss=false,cash_only=false;
    int days=0,samples=0;
    double net=0,margin=0,prob=0,scale=1;
    const Head* h=nullptr;
    double chance(double coins=0)const{
        if(!ready)return 0.;
        // Translate the remaining gap into units of prediction error.
        const double miss=-(margin+coins+.5)/scale;
        const auto q=h->quantile;
        const auto i=std::lower_bound(q,q+99,miss)-q;
        if(!i)return .99;
        if(i==99)return .01;
        const double t=(miss-q[i-1])/std::max(1.e-10,q[i]-q[i-1]);
        return 1.-.01*(i+t);
    }
    explicit Forecast(const State& s):boss(s.paid>=12),days(s.left),samples(s.nrecent){
        if(days<=0||days>12||samples<4)return;
        if(boss){
            // The landlord can be defeated before payment. Do not issue an
            // out-of-domain probability. Give a conditional balance only.
            double total=0.,high=s.recent[0];
            for(int j=0;j<samples;++j){
                total+=s.recent[j];high=std::max(high,double(s.recent[j]));
            }
            cash_only=true;net=(total-high)/(samples-1)-1.;
            margin=s.coins+days*net-s.rent;
            return;
        }
        h=HEADS+group(days);
        auto x=visible(s);
        double ln=0;
        for(int i=0;i<NF;i++){net+=x[i]*h->pace[i];ln+=x[i]*h->spread[i];}
        net=std::clamp(net,-12.,std::max(24.,4.*x[1]+25.));
        scale=days*std::clamp(std::exp(std::clamp(ln,-1.,5.)),.65,120.);
        margin=s.coins+net*days-s.rent;
        ready=true;prob=chance();
    }
};
}

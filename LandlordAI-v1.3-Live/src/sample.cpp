// Offline rent forecast training only. Uses the installed v0.7 evaluator unchanged.
#include "visible.hpp"
#include "../../LandlordAI-Fast-v0.7/src/environment.hpp"
#include <iostream>
#include <fstream>
int main(int argc,char** argv) try{
    if(argc!=5)return 2;
    const auto start=std::stoull(argv[1]);
    int n=std::stoi(argv[2]),stress=std::stoi(argv[3]);
    Weights w{};for(double& a:w)if(!(std::cin>>a)||a<.1||a>2.5)return 3;
    std::ofstream output(argv[4],std::ios::binary);
    if(!output)return 4;
    int rows=0;
    for(int i=0;i<n;i++){
        lab::Run game(start+i,stress,w);
        auto& s=game.s;
        std::array<float,ev8::NF+6> row{};
        bool pending=false;
        int begin=0,target=-1;
        RNG select{(start+i)^0x8620af91ULL};
        while(!game.done && s.paid<12){
            if(target<0)target=1+select.pick(s.left);
            game.manage();
            if(s.left==target && s.nrecent>=4){
                auto f=ev8::visible(s);
                std::copy(f.begin(),f.end(),row.begin());
                begin=s.coins;
                row[ev8::NF]=s.rent-s.coins;
                row[ev8::NF+1]=s.left;
                row[ev8::NF+2]=s.paid;
                row[ev8::NF+3]=i;
                pending=true;
            }
            const bool due=s.left==1;
            game.tick();
            if(due || s.coins<=0){
                if(pending){
                    row[ev8::NF+4]=s.coins-begin;
                    row[ev8::NF+5]=s.coins>=s.rent;
                    output.write(reinterpret_cast<const char*>(row.data()),sizeof(row));++rows;
                }
                pending=false;target=-1;
            }
            game.settle();
        }
    }
    output.close();
    if(!output)return 5;
    std::cout<<rows<<" samples\n";
} catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}

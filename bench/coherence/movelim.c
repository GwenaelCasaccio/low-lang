// chaîne : add rax,1 puis k mov r,r enchaînés ; cycles par itération (calibrés par une chaîne d'add)
#define _GNU_SOURCE
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
static double ns(void){struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec*1e9+t.tv_nsec;}
#define N 100000000UL
static double run_adds(void){unsigned long x=0;double a=ns();for(unsigned long i=0;i<N;i++)__asm__ volatile("add $1,%0":"+r"(x));return (ns()-a)/N;}
static double run_movs(int k){unsigned long x=0,y=0;double a=ns();
 for(unsigned long i=0;i<N;i++){
  if(k==2)__asm__ volatile("add $1,%0\n\tmov %0,%1\n\tmov %1,%0":"+r"(x),"+r"(y));
  else if(k==4)__asm__ volatile("add $1,%0\n\tmov %0,%1\n\tmov %1,%0\n\tmov %0,%1\n\tmov %1,%0":"+r"(x),"+r"(y));
  else __asm__ volatile("add $1,%0\n\tmov %0,%1\n\tmov %1,%0\n\tmov %0,%1\n\tmov %1,%0\n\tmov %0,%1\n\tmov %1,%0":"+r"(x),"+r"(y));
 }return (ns()-a)/N;}
int main(int c,char**v){cpu_set_t s;CPU_ZERO(&s);CPU_SET(atoi(v[1]),&s);sched_setaffinity(0,sizeof s,&s);
 double best_add=1e9,b2=1e9,b4=1e9,b6=1e9;
 for(int t=0;t<5;t++){double a=run_adds();if(a<best_add)best_add=a;a=run_movs(2);if(a<b2)b2=a;a=run_movs(4);if(a<b4)b4=a;a=run_movs(6);if(a<b6)b6=a;}
 printf("cpu %s: add+2 mov %.2f, add+4 mov %.2f, add+6 mov %.2f cycles/iter (1 add = 1 cycle)\n",v[1],b2/best_add,b4/best_add,b6/best_add);}

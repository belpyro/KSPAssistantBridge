using System;using System.Collections.Generic;using System.Text;using System.Threading;using KSPAssistantBridge.Core;
class CoreHarness {
 const string Token="test-only-token-0123456789abcdef0123456789";
 static void Check(bool condition,string message){if(!condition)throw new Exception(message);}
 static void Wait(Func<bool> condition){for(int i=0;i<500;i++){if(condition())return;Thread.Sleep(10);}throw new Exception("timed out");}
 static Capture Capture(string epoch){return new Capture{Epoch=epoch,Scene="EDITOR",SaveId="test",UniversalTime=42};}
 static void SelfTest(){
  Check(HttpServer.TokenMatches(Token,Token),"valid token");Check(!HttpServer.TokenMatches(Token,"wrong"),"wrong token");Check(!HttpServer.TokenMatches(Token,Token+"x"),"token suffix");
  var bytes=Data.Json(Data.Map("unicode","РД-100", "rows",new List<object>{Data.Map("n",1.25,"none",null,"valid",true)}));
  Check(!Encoding.UTF8.GetString(bytes).Contains("__type"),"plain JSON without CLR metadata");
  using(var store=new DocumentStore()){
   store.Reset("old");for(int i=0;i<1000;i++)store.Offer("status",Capture("old").Envelope("status",i,Data.Map("n",i),true,null));
   store.Reset("new");store.Offer("status",Capture("new").Envelope("status",1001,Data.Map("n",1001),true,null));
   Wait(()=>store.Read().ContainsKey("status"));var doc=store.Read()["status"];
   Check((string)doc.Envelope["epoch"]=="new","old serialization cannot overwrite new context");
   Check(Convert.ToInt64(doc.Envelope["revision"])==1001,"latest revision survives coalescing");
   store.Offer("stale",Capture("old").Envelope("stale",2000,Data.Map("bad",true),true,null));Thread.Sleep(50);Check(!store.Read().ContainsKey("stale"),"reject stale producer");
  }
  var events=new EventBuffer(3);for(int i=0;i<5;i++)events.Add("e","sample",i,null);
  var page=events.Since(1,10,"e");Check((bool)page["gap"],"event cursor gap");Check(((List<object>)page["items"]).Count==3,"event ring is bounded");
  Console.WriteLine("PASS core auth, serialization, coalescing, epoch isolation, bounded events");
 }
 static void Serve(int port, bool lan){
  using(var store=new DocumentStore()){
   store.Reset("fixture");var capture=Capture("fixture");var events=new EventBuffer();events.Add("fixture","stage_activated",42,Data.Map("stage",2));
   var parts=new List<object>{Data.Map("id","rd100","name","rd100","title","РД-100","available",true,"purchased",false),Data.Map("id","rd103","name","rd103","title","RD-103","available",false)};
   store.Offer("catalog/parts",capture.Envelope("catalog/parts",1,Data.Map("items",parts),true,null));
   store.Offer("status",capture.Envelope("status",2,Data.Map("scene","EDITOR"),true,null));
   store.Offer("editor",capture.Envelope("editor",3,Data.Map("name","fixture","wet_mass_kg",1000,"parts",new List<object>()),true,null));
   store.Offer("telemetry",capture.Envelope("telemetry",4,Data.Map("id","vessel-1","met_s",12,"surface_speed_m_s",2200),true,null));
   Wait(()=>store.Read().Count==4);
   using(var server=new HttpServer(store,events,lan ? "lan" : "127.0.0.1",port,Token,lan)){
    server.Start();Console.WriteLine("READY");Console.Out.Flush();Console.ReadLine();
   }
  }
 }
 static int Main(string[] args){try{if(args.Length>0&&args[0]=="serve")Serve(int.Parse(args[1]), args.Length > 2 && args[2] == "lan");else SelfTest();return 0;}catch(Exception ex){Console.Error.WriteLine(ex);return 1;}}
}

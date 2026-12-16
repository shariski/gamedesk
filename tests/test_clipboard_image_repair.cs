using System;
using System.Drawing;
using System.IO;
public static class ClipboardRepairTests {
    static void Check(bool value,string message){if(!value)throw new Exception(message);}
    static byte[] Image(int height){
        var b=new byte[140];
        BitConverter.GetBytes(124).CopyTo(b,0);BitConverter.GetBytes(2).CopyTo(b,4);BitConverter.GetBytes(height).CopyTo(b,8);
        BitConverter.GetBytes((short)1).CopyTo(b,12);BitConverter.GetBytes((short)32).CopyTo(b,14);BitConverter.GetBytes(3).CopyTo(b,16);
        BitConverter.GetBytes(0x00FF0000).CopyTo(b,40);BitConverter.GetBytes(0x0000FF00).CopyTo(b,44);BitConverter.GetBytes(0x000000FF).CopyTo(b,48);BitConverter.GetBytes(0xFF000000u).CopyTo(b,52);
        byte[] pixels={0,0,255,255,0,255,0,255,255,0,0,255,255,255,255,255};Buffer.BlockCopy(pixels,0,b,124,16);return b;
    }
    public static int Main(){
        byte[] input=Image(-2),before=(byte[])input.Clone();var converted=ClipboardImageCodec.Convert(input);
        Check(converted!=null && converted.Width==2 && converted.Height==2,"Valid top-down Mac V5 image must convert");
        Check(BitConverter.ToInt32(converted.Dib,0)==40 && BitConverter.ToInt32(converted.Dib,16)==0 && converted.Dib.Length==56,"Output must be canonical BI_RGB with exact payload size");
        for(int i=0;i<input.Length;i++)Check(input[i]==before[i],"Input pixels/header must not be mutated");
        using(var stream=new MemoryStream(converted.Png))using(var bitmap=new Bitmap(stream)) {
            Check(bitmap.GetPixel(0,0).R==255 && bitmap.GetPixel(0,1).B==255,"Top-down PNG must preserve row order and colors");
        }
        using(var stream=new MemoryStream(ClipboardImageCodec.Convert(Image(2)).Png))using(var bitmap=new Bitmap(stream))
            Check(bitmap.GetPixel(0,0).B==255,"Bottom-up images must be flipped when encoded as PNG");
        var alpha=Image(-2);for(int i=127;i<alpha.Length;i+=4)alpha[i]=0;
        using(var stream=new MemoryStream(ClipboardImageCodec.Convert(alpha).Png))using(var bitmap=new Bitmap(stream))
            Check(bitmap.GetPixel(0,0).A==255,"Unused all-zero screenshot alpha must not create a transparent PNG");
        Check(ClipboardImageCodec.Convert(new byte[10])==null,"Truncated data must be rejected");
        var bad=Image(-2);BitConverter.GetBytes(int.MaxValue).CopyTo(bad,4);Check(ClipboardImageCodec.Convert(bad)==null,"Overflow/huge dimensions must be rejected");
        bad=Image(-2);BitConverter.GetBytes(24).CopyTo(bad,14);Check(ClipboardImageCodec.Convert(bad)==null,"Unsupported pixel layouts must not be rewritten");
        var canonical=ClipboardImageCodec.Convert(converted.Dib);
        Check(canonical!=null && canonical.Dib.Length==converted.Dib.Length,"Legacy canonical bitmap must remain compatible");
        for(int i=0;i<converted.Dib.Length;i++)Check(canonical.Dib[i]==converted.Dib[i],"Canonical bitmap round-trip must preserve pixels");
        Console.WriteLine("PASS: canonical bitmap, lossless colors, row order, screenshot alpha, source preservation, bounds and canonical round-trip.");return 0;
    }
}
